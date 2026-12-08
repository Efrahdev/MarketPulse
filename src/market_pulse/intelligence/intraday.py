"""L1 intraday: today's provisional panel row, built from the canonical 15-minute buckets.

Only completed 15-minute slots are used, and a slot is complete for a decision only when its last minute
is available (minute rule in availability.py), so the 11:30 reading never sees an 11:30 trade. The same
source rule as the charts applies (market_view.read_buckets -> PREFERRED_CANDLES): one SQL definition of
a bucket for the whole app.

Fields NSE publishes only after the close (delivery, trades, NSE previous close) stay NaN on this row.
Nothing is filled: a stock with a missing slot has no volume for today, a stock with no futures bars has
no OI reading.

Time-adjusted relative volume compares today's volume through slot k with the median volume through the
same slot over the previous `rvol_lookback` sessions that cover it fully. The past-session profile is read
once per session and kept in memory (VolumeProfile), so a 15-minute refresh reads only today's minutes.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from threading import Lock
import warnings

import numpy as np

from market_pulse.admission import ADMISSION

from . import availability
from .settings import model

SLOT_MINUTES = 15
MISSING = object()  # a contract that traded yesterday but whose OI is not stored
FIRST_SLOT = time(9, 15)
FUTURE_ID = None  # connectors.kite.history.FUTURE, imported on first use


def last_complete_slot(session, as_of: datetime, close: time = time(15, 30)) -> int:
    """Index of the newest slot whose last minute may be used at `as_of` (-1: none yet)."""
    begin = availability.at(session, FIRST_SLOT)
    end = availability.at(session, close)
    usable = min(as_of, end + timedelta(minutes=1)) - timedelta(minutes=1)  # bar_start + 1 min <= as_of
    if usable < begin + timedelta(minutes=SLOT_MINUTES - 1):
        return -1
    span = (usable - begin).total_seconds() // 60
    last = int((span + 1) // SLOT_MINUTES) - 1
    closing_slots = int((end - begin).total_seconds() // 60 // SLOT_MINUTES)
    return min(last, closing_slots - 1)


def slot_cutoff(session, slot: int) -> datetime:
    """Exclusive end of `slot` (the read range for slots 0..slot)."""
    return availability.at(session, FIRST_SLOT) + timedelta(minutes=SLOT_MINUTES * (slot + 1))


def future_underlying(instrument_id, mapping=None):
    """Underlying of an NFO futures id: market.instrument_underlying when known, else the Kite name."""
    global FUTURE_ID
    if mapping and instrument_id in mapping:
        return mapping[instrument_id]
    if not instrument_id.startswith("NFO:"):
        return None
    if FUTURE_ID is None:
        from market_pulse.connectors.kite.history import FUTURE
        FUTURE_ID = FUTURE
    match = FUTURE_ID.fullmatch(instrument_id[4:])
    return match.group(1) if match else None


def futures_ids(conn, symbols, start, end):
    """{instrument_id: underlying} of the stock futures with minutes in [start, end)."""
    wanted = set(symbols)
    mapping = {}
    if conn.execute("""SELECT count(*) FROM information_schema.tables
                       WHERE table_schema='market' AND table_name='instrument_underlying'""").fetchone()[0]:
        mapping = dict(conn.execute("SELECT instrument_id, underlying FROM market.instrument_underlying").fetchall())
    ids = [r[0] for r in conn.execute("""
        SELECT DISTINCT instrument_id FROM market.bars_1m
        WHERE bar_start >= ? AND bar_start < ? AND instrument_id LIKE 'NFO:%FUT'""", [start, end]).fetchall()]
    result = {}
    for instrument in ids:
        underlying = future_underlying(instrument, mapping)
        if underlying in wanted:
            result[instrument] = underlying
    return result


MIN_SLOT_MINUTES = SLOT_MINUTES - 2   # a slot with fewer stored minutes is a gap, not a reading


def _full(bar):
    return bar.volume is not None and bar.minutes >= MIN_SLOT_MINUTES


def covered_through(bars, last_slot):
    """(k, bars of slots 0..k): the newest slot k <= last_slot such that every slot 0..k is stored with
    its minutes and volume. k = -1 when slot 0 itself is missing. Volume and VWAP are read through k only,
    and time-adjusted relative volume compares the same k, so a missing or partial slot never mixes a
    shorter day with a longer one (seen on 4 Dec 2026: one websocket minute at 15:15 holding the whole
    day's volume)."""
    by_slot = {b.slot: b for b in bars}
    chosen = []
    for k in range(last_slot + 1):
        bar = by_slot.get(k)
        if bar is None or not _full(bar):
            break
        chosen.append(bar)
    return len(chosen) - 1, chosen


def build_row(symbols, buckets, last_slot, session, previous_contract_oi=None, futures=None, index_ids=None):
    """The provisional row from today's buckets.

    `buckets`: {(instrument_id, day): [Candle]} for today; `futures`: {instrument_id: underlying}, nearest
    expiry first; `previous_contract_oi`: {instrument_id: NSE OI of that contract at the previous session's
    close}. The OI change adds each live contract's own change, as NSE's fut_oi_change does, so the contract
    that expired yesterday never shows as a fall in positions (a contract listed today starts from zero);
    `index_ids`: {index name: instrument id} read from Kite (Nifty 500 is not offered by Kite).
    Returns (values, coverage)."""
    N = len(symbols)
    col = {s: j for j, s in enumerate(symbols)}
    out = {name: np.full(N, np.nan) for name in ("open", "high", "low", "close", "volume", "turnover", "vwap",
                                                  "fut_oi", "fut_oi_change", "fut_volume", "fut_near_close")}
    through = np.full(N, -1, dtype=int)   # per stock: volume is read through this slot
    slot_close = np.full((last_slot + 1, N), np.nan)  # today's close at each completed slot (Rotation Impulse)
    priced = complete = 0
    for symbol, j in col.items():
        bars = [b for b in buckets.get((f"NSE:{symbol}", session), ()) if b.slot <= last_slot]
        if not bars:
            continue
        bars.sort(key=lambda b: b.slot)
        priced += 1
        out["open"][j] = bars[0].open
        out["high"][j] = max(b.high for b in bars)
        out["low"][j] = min(b.low for b in bars)
        out["close"][j] = bars[-1].close
        for b in bars:
            slot_close[b.slot, j] = b.close
        k, full = covered_through(bars, last_slot)
        through[j] = k
        if k >= 0 and all(b.weighted is not None for b in full):
            complete += k == last_slot
            volume = float(sum(b.volume for b in full))
            weighted = float(sum(b.weighted for b in full))
            out["volume"][j] = volume
            out["turnover"][j] = weighted
            out["vwap"][j] = weighted / volume if volume > 0 else np.nan
    per_stock = {}
    for instrument, underlying in (futures or {}).items():
        bars = [b for b in buckets.get((instrument, session), ()) if b.slot <= last_slot]
        if bars:
            per_stock.setdefault(underlying, []).append((instrument, sorted(bars, key=lambda b: b.slot)))
    with_oi = 0
    for underlying, contracts in per_stock.items():
        j = col.get(underlying)
        if j is None:
            continue
        latest = [c[-1].oi for _, c in contracts]
        if all(v is not None and v > 0 for v in latest):  # all live contracts, as NSE adds all expiries
            with_oi += 1
            out["fut_oi"][j] = float(sum(latest))
            if previous_contract_oi is not None:
                before = [previous_contract_oi.get(instrument, MISSING) for instrument, _ in contracts]
                if all(b is not MISSING for b in before):
                    out["fut_oi_change"][j] = float(sum(v - (b or 0) for v, b in zip(latest, before)))
        volumes = [sum(b.volume for b in c) if all(b.volume is not None for b in c) else None for _, c in contracts]
        if all(v is not None for v in volumes):
            out["fut_volume"][j] = float(sum(volumes))
        out["fut_near_close"][j] = contracts[0][1][-1].close  # `futures` is in expiry order: nearest first
    with np.errstate(divide="ignore", invalid="ignore"):
        basis = (out["fut_near_close"] / out["close"] - 1.0) * 100.0
    out["basis"] = np.where(np.isfinite(basis), basis, np.nan)
    index = {}
    for name, instrument in (index_ids or {}).items():
        bars = [b for b in buckets.get((instrument, session), ()) if b.slot <= last_slot]
        index[name] = max(bars, key=lambda b: b.slot).close if bars else np.nan
    out["_index"] = index
    out["_through_slot"] = through
    out["_slot_close"] = slot_close
    out["_expiry"] = is_stock_expiry(session)
    coverage = {"stocks": N, "priced": priced, "volume_through_last_slot": int(complete),
                "futures_oi": with_oi, "slot": last_slot}
    return out, coverage


def is_stock_expiry(session):
    from market_pulse.connectors.kite.history import monthly_expiry
    return session == monthly_expiry(session.year, session.month)


class VolumeProfile:
    """Median cumulative volume through each slot over the previous sessions, per stock. Read once per
    session (snapshot priority, never on a request) and reused by every 15-minute refresh."""
    def __init__(self):
        self.lock = Lock()
        self.key = None
        self.profile = None   # [slots, N]
        self.sessions = 0
        self.history = None   # {"days": [...], "close": [days, slots, N], "cumvol": [days, slots, N]}

    def get(self, conn, symbols, session, read=None):
        lookback = model()["intraday"]["rvol_lookback"]
        key = (tuple(symbols), session, lookback)
        with self.lock:
            if self.key == key:
                return self.profile
        past = _previous_sessions(session, lookback)
        if not past:
            return None
        read = read or _read
        buckets = read(conn, [f"NSE:{s}" for s in symbols], availability.at(past[0], time(0, 0)),
                       availability.at(session, time(0, 0)))
        profile = compute_profile(symbols, buckets, past)
        history = slot_history(symbols, buckets, past)
        with self.lock:
            self.key, self.profile, self.sessions, self.history = key, profile, len(past), history
        return profile


def compute_profile(symbols, buckets, past, slots=25):
    """[slots, N] median cumulative volume through slot k (NaN when fewer than half the days cover it)."""
    N = len(symbols)
    stack = np.full((len(past), slots, N), np.nan)
    for d, day in enumerate(past):
        ADMISSION.pause()  # read once per session in the engine; a user's request goes first
        for j, symbol in enumerate(symbols):
            bars = sorted((b for b in buckets.get((f"NSE:{symbol}", day), ()) if b.slot < slots),
                          key=lambda b: b.slot)
            running = 0.0
            for k, bar in enumerate(bars):
                if bar.slot != k or not _full(bar):
                    break  # a gap: later slots of this day are not comparable
                running += bar.volume
                stack[d, k, j] = running
    enough = np.sum(~np.isnan(stack), axis=0) >= max(1, len(past) // 2)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN columns: handled by `enough`
        median = np.nanmedian(stack, axis=0)
    return np.where(enough, median, np.nan)


def slot_history(symbols, buckets, past, slots=25):
    """Close and cumulative volume at each slot of the previous sessions ([days, slots, N]; NaN after a gap for
    the volume, as in compute_profile): the same-time history the Rotation Impulse is calibrated on."""
    N = len(symbols)
    close = np.full((len(past), slots, N), np.nan)
    cumvol = np.full((len(past), slots, N), np.nan)
    for d, day in enumerate(past):
        ADMISSION.pause()
        for j, symbol in enumerate(symbols):
            running, gap = 0.0, False
            for bar in sorted((b for b in buckets.get((f"NSE:{symbol}", day), ()) if b.slot < slots),
                              key=lambda b: b.slot):
                close[d, bar.slot, j] = bar.close
                if gap or not _full(bar) or (bar.slot > 0 and np.isnan(cumvol[d, bar.slot - 1, j])):
                    gap = True
                    continue
                running += bar.volume
                cumvol[d, bar.slot, j] = running
    return {"days": list(past), "close": close, "cumvol": cumvol}


def time_adjusted_rvol(today_volume, profile, through):
    """Today's volume through slot k / the median of earlier sessions through the same k, per stock."""
    if profile is None:
        return None
    through = np.asarray(through)
    rvol = np.full(len(today_volume), np.nan)
    ok = (through >= 0) & (through < profile.shape[0])
    base = np.full(len(today_volume), np.nan)
    base[ok] = profile[through[ok], np.flatnonzero(ok)]
    with np.errstate(divide="ignore", invalid="ignore"):
        rvol = today_volume / base
    return np.where(np.isfinite(rvol) & (base > 0), rvol, np.nan)


def _previous_sessions(session, count):
    days, day = [], session
    while len(days) < count:
        day = availability.previous_session(day)
        days.append(day)
        if (session - day).days > 400:
            break
    return sorted(days)


def _read(conn, ids, start, cutoff):
    from market_pulse.web.market_view import read_buckets
    return read_buckets(conn, ids, start, cutoff)


PROFILE = VolumeProfile()


def provisional_row(conn, panel, session, as_of, read=None, profile=PROFILE):
    """(values, rvol, coverage) for `session` at `as_of`, or None before the first slot completes."""
    close = availability.at(session, time(15, 30))
    last = last_complete_slot(session, as_of)
    if last < 0:
        return None
    start = availability.at(session, time(0, 0))
    cutoff = min(slot_cutoff(session, last), close)
    futures = futures_ids(conn, panel.symbols, start, cutoff)
    index_ids = {"Nifty 50": "NSE:NIFTY 50"}
    ids = [f"NSE:{s}" for s in panel.symbols] + list(futures) + list(index_ids.values())
    read = read or _read
    buckets = read(conn, ids, start, cutoff)
    previous = previous_contract_oi(conn, futures, panel.sessions[-1]) if panel.T else None
    values, coverage = build_row(panel.symbols, buckets, last, session, previous,
                                 _expiry_ordered(futures), index_ids)
    rvol = time_adjusted_rvol(values["volume"], profile.get(conn, panel.symbols, session, read),
                              values["_through_slot"])
    coverage["rvol_profile_sessions"] = profile.sessions
    return values, rvol, coverage


MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def contract_month(instrument_id):
    """(year, month) of a Kite monthly futures id such as NFO:RELIANCE26DECFUT."""
    name = instrument_id[4:-3]
    return 2000 + int(name[-5:-3]), MONTHS.index(name[-3:]) + 1


def previous_contract_oi(conn, futures, previous_session):
    """{instrument_id: OI at the previous close} from the NSE F&O bhavcopy; None for a contract not listed
    then (it starts from zero); a contract listed then without OI is left out (its change is unknown)."""
    if not futures:
        return {}
    rows = conn.execute("""
        SELECT underlying, year(expiry_date), month(expiry_date), oi_shares FROM clean.futures_1d
        WHERE trade_date = ? AND underlying IN (SELECT unnest(?::VARCHAR[]))""",
                        [previous_session, sorted(set(futures.values()))]).fetchall()
    known = {(u, y, m): oi for u, y, m, oi in rows}
    listed = {u for u, *_ in rows}
    result = {}
    for instrument, underlying in futures.items():
        key = (underlying, *contract_month(instrument))
        if key in known:
            if known[key] is not None:
                result[instrument] = float(known[key])
        elif underlying in listed:
            result[instrument] = None
    return result


def _expiry_ordered(futures):
    """Futures in expiry order (nearest first), so build_row's nearest contract is the first one."""
    return dict(sorted(futures.items(), key=lambda item: contract_month(item[0])))
