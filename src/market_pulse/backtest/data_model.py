"""Backtest-ready data model (tracker item 25). No backtest runs here; this is what vendor data must look like and
the point-in-time facts a backtest needs, so a vendor's files can be checked the day they arrive.

1. Vendor import format: `SCHEMAS` (one per dataset) and `validate(kind, frame)`, which lists every problem instead
   of fixing anything. Prices are as traded (unadjusted); adjustment uses the corporate-action register.
2. Expiry calendar: NSE monthly stock futures expire on the last Thursday of the month up to August 2025 and on the
   last Tuesday from 1 September 2025 (SEBI approval, 17 Jun 2025); a holiday moves expiry to the previous session.
   `monthly_expiry` needs the vendor's own trading sessions, because the app's holiday file covers 2026 onward only.
3. Point-in-time F&O list: `Membership`, built from dated intervals (or inferred from futures rows), answers "was this
   stock in F&O at the close of day d?". Never today's list applied to the past: that is survivorship bias.
4. Corporate actions: the one register, config/quant_corporate_actions_2026_research.json, read by nse/adjust.py.
   `check_register` lists malformed events; vendor-supplied actions must be added there, with evidence.
"""
from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

TUESDAY_FROM = date(2025, 9, 1)
THURSDAY, TUESDAY = 3, 1

# ---------------------------------------------------------------- 1. vendor import format
# column: (kind, required). kinds: date, str, float, int. Keys must be unique per dataset.
SCHEMAS = {
    "equity_daily": {
        "columns": {"date": ("date", True), "symbol": ("str", True), "open": ("float", True), "high": ("float", True),
                    "low": ("float", True), "close": ("float", True), "prev_close": ("float", True),
                    "volume": ("int", True), "delivery_qty": ("int", False), "series": ("str", False)},
        "key": ("date", "symbol"),
    },
    "futures_daily": {
        "columns": {"date": ("date", True), "symbol": ("str", True), "expiry": ("date", True), "open": ("float", True),
                    "high": ("float", True), "low": ("float", True), "close": ("float", True),
                    "settle": ("float", False), "volume_contracts": ("int", True), "lot_size": ("int", True),
                    "oi_contracts": ("int", True), "oi_change_contracts": ("int", False)},
        "key": ("date", "symbol", "expiry"),
    },
    "minute": {
        "columns": {"timestamp": ("datetime", True), "symbol": ("str", True), "instrument": ("str", True),
                    "expiry": ("date", False), "open": ("float", True), "high": ("float", True),
                    "low": ("float", True), "close": ("float", True), "volume": ("int", True), "oi": ("int", False)},
        "key": ("timestamp", "instrument"),
    },
    "fno_membership": {
        "columns": {"symbol": ("str", True), "from": ("date", True), "to": ("date", False), "source": ("str", True)},
        "key": ("symbol", "from"),
    },
}


def validate(kind: str, frame: pd.DataFrame) -> list[str]:
    """Every problem with a vendor frame, in plain words; an empty list means it may be imported."""
    spec = SCHEMAS[kind]
    problems = []
    cols = spec["columns"]
    missing = [c for c, (_, req) in cols.items() if req and c not in frame.columns]
    if missing:
        return [f"missing required column(s): {', '.join(missing)}"]
    for c, (typ, req) in cols.items():
        if c not in frame.columns:
            continue
        s = frame[c]
        if req and s.isna().any():
            problems.append(f"{c}: {int(s.isna().sum())} empty value(s) in a required column")
        v = s.dropna()
        if typ in ("float", "int"):
            num = pd.to_numeric(v, errors="coerce")
            if num.isna().any():
                problems.append(f"{c}: {int(num.isna().sum())} value(s) are not numbers")
            if typ == "int" and (num.dropna() % 1 != 0).any():
                problems.append(f"{c}: whole numbers expected")
            if c not in ("oi_change_contracts",) and (num.dropna() < 0).any():
                problems.append(f"{c}: negative values")
        elif typ in ("date", "datetime"):
            if pd.to_datetime(v, errors="coerce").isna().any():
                problems.append(f"{c}: values that are not dates")
    key = list(spec["key"])
    dup = frame.duplicated(key).sum()
    if dup:
        problems.append(f"{int(dup)} duplicate row(s) on {', '.join(key)}")
    if {"open", "high", "low", "close"} <= set(frame.columns):
        o, h, l, c = (pd.to_numeric(frame[x], errors="coerce") for x in ("open", "high", "low", "close"))
        bad = ((h < pd.concat([o, c, l], axis=1).max(axis=1)) | (l > pd.concat([o, c, h], axis=1).min(axis=1))).sum()
        if bad:
            problems.append(f"{int(bad)} row(s) where high/low do not contain open and close")
        if ((o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)).sum():
            problems.append("prices must be above zero")
    if kind == "fno_membership" and "to" in frame.columns:
        f, t = pd.to_datetime(frame["from"], errors="coerce"), pd.to_datetime(frame["to"], errors="coerce")
        if (t.notna() & (t < f)).any():
            problems.append("an interval ends before it starts")
    return problems


# ---------------------------------------------------------------- 2. expiry calendar
def expiry_weekday(month_end: date) -> int:
    """The weekday NSE monthly stock futures expire on, for the month ending at `month_end`."""
    return TUESDAY if month_end >= TUESDAY_FROM else THURSDAY


def monthly_expiry(year: int, month: int, sessions) -> date:
    """The monthly stock-futures expiry: the last Thursday (to Aug 2025) or Tuesday (from Sep 2025) of the month,
    moved back to the previous trading session when it is a holiday. `sessions`: the trading days (vendor data)."""
    sessions = set(sessions)
    last = date(year, month, calendar.monthrange(year, month)[1])
    month_sessions = [d for d in sessions if d.year == year and d.month == month]
    if not month_sessions:
        raise ValueError(f"no trading sessions given for {year}-{month:02d}")
    wd = expiry_weekday(last)
    day = last - timedelta(days=(last.weekday() - wd) % 7)
    while day not in sessions:
        day -= timedelta(days=1)
        if day.month != month:
            raise ValueError(f"no trading session on or before the {year}-{month:02d} expiry weekday")
    return day


def expiries(sessions) -> list[date]:
    """Every monthly expiry in the months the sessions cover."""
    months = sorted({(d.year, d.month) for d in sessions})
    return [monthly_expiry(y, m, sessions) for y, m in months]


def check_expiries(frame: pd.DataFrame, sessions) -> list[str]:
    """Futures rows whose expiry is not a monthly expiry by the calendar (weekly or vendor errors)."""
    sessions = set(sessions)
    known = {}
    out = []
    for e in sorted(pd.to_datetime(frame["expiry"]).dt.date.unique()):
        k = (e.year, e.month)
        if k not in known:
            try:
                known[k] = monthly_expiry(e.year, e.month, sessions)
            except ValueError as exc:
                out.append(str(exc))
                continue
        if e != known[k]:
            out.append(f"expiry {e} is not the {e:%b %Y} monthly expiry ({known[k]})")
    return out


# ---------------------------------------------------------------- 3. point-in-time F&O list
@dataclass
class Membership:
    """F&O membership by date: symbol -> [(from, to or None)]. Intervals are inclusive."""
    spans: dict = field(default_factory=dict)

    @classmethod
    def from_frame(cls, frame: pd.DataFrame) -> "Membership":
        problems = validate("fno_membership", frame)
        if problems:
            raise ValueError("; ".join(problems))
        m = cls()
        for d in frame.sort_values(["symbol", "from"]).to_dict("records"):
            to = d.get("to")
            to = None if to is None or pd.isna(to) else pd.Timestamp(to).date()
            m.spans.setdefault(d["symbol"], []).append((pd.Timestamp(d["from"]).date(), to))
        for sym, spans in m.spans.items():
            for (a0, a1), (b0, _) in zip(spans, spans[1:]):
                if a1 is None or a1 >= b0:
                    raise ValueError(f"{sym}: membership intervals overlap ({a0} and {b0})")
        return m

    @classmethod
    def from_futures(cls, futures: pd.DataFrame) -> "Membership":
        """Inferred from futures rows: a stock is a member on every day it has a listed future. A gap of a day or
        more without one ends the interval."""
        m = cls()
        days = sorted(pd.to_datetime(futures["date"]).dt.date.unique())
        index = {d: i for i, d in enumerate(days)}
        for sym, g in futures.groupby("symbol"):
            ds = sorted({index[d] for d in pd.to_datetime(g["date"]).dt.date})
            start = prev = ds[0]
            for i in ds[1:] + [None]:
                if i is None or i != prev + 1:
                    m.spans.setdefault(sym, []).append((days[start], days[prev]))
                    if i is not None:
                        start = i
                if i is not None:
                    prev = i
        return m

    def member(self, symbol: str, day: date) -> bool:
        return any(a <= day and (b is None or day <= b) for a, b in self.spans.get(symbol, ()))

    def members(self, day: date) -> set[str]:
        return {s for s in self.spans if self.member(s, day)}


# ---------------------------------------------------------------- 4. corporate actions
REGISTER = Path(__file__).resolve().parents[3] / "config" / "quant_corporate_actions_2026_research.json"
KINDS = ("share_count", "complex", "verified_extreme")   # verified_extreme: a real price jump, nothing to adjust


def check_register(path: Path = REGISTER) -> list[str]:
    """Malformed register events (the register adjust.py and Atlas read)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out, seen = [], set()
    for i, e in enumerate(data.get("events", [])):
        tag = f"event {i} ({e.get('symbol')}, {e.get('ex_date')})"
        if not e.get("symbol") or not e.get("ex_date"):
            out.append(f"{tag}: symbol and ex_date are required")
            continue
        try:
            date.fromisoformat(e["ex_date"])
        except ValueError:
            out.append(f"{tag}: ex_date is not a date")
        if e.get("kind") not in KINDS:
            out.append(f"{tag}: unknown kind {e.get('kind')!r}")
        if e.get("kind") == "share_count" and not (isinstance(e.get("numerator"), (int, float)) and
                                                   isinstance(e.get("denominator"), (int, float)) and
                                                   e["numerator"] > 0 and e["denominator"] > 0):
            out.append(f"{tag}: a share-count event needs a positive numerator and denominator")
        if not e.get("evidence"):
            out.append(f"{tag}: no evidence")
        if (e["symbol"], e["ex_date"], e.get("kind")) in seen:
            out.append(f"{tag}: duplicate")
        seen.add((e["symbol"], e["ex_date"], e.get("kind")))
    return out
