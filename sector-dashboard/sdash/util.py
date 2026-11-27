"""Small pure helpers: header normalising, value parsing, time maths, quantiles."""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

# India has no daylight saving, so a fixed offset is exact and needs no tz database.
IST = timezone(timedelta(hours=5, minutes=30))

MISSING_TOKENS = {"", "-", "—", "–", "na", "n/a", "nan", "none", "null", "∅"}


def norm_header(h: str) -> str:
    """'Price %' / 'price%' / ' PRICE,  % ' all become 'price %'."""
    h = (h or "").replace("﻿", "").strip().lower().replace("%", " % ")
    h = re.sub(r"[^a-z0-9%!&]+", " ", h)
    return re.sub(r"\s+", " ", h).strip()


def slug(s: str) -> str:
    s = norm_header(s).replace("%", "pct")
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s or "col"


def norm_symbol(s: str) -> str:
    s = (s or "").strip().strip('"').strip()
    if ":" in s:  # NSE:RELIANCE -> RELIANCE
        s = s.split(":", 1)[1]
    return s.upper()


def parse_value(raw):
    """Return (value, ok). Blank-like cells give (None, True): missing, never zero.
    Text that is not a number gives (None, False)."""
    if raw is None:
        return None, True
    s = str(raw).strip().strip('"').strip()
    if s.lower() in MISSING_TOKENS:
        return None, True
    s2 = (s.replace("−", "-").replace(",", "").replace("%", "")
           .replace(" ", "").replace(" ", ""))
    low = s2.lower()
    if low in ("true", "yes"):
        return 1.0, True
    if low in ("false", "no"):
        return 0.0, True
    try:
        v = float(s2)
    except ValueError:
        return None, False
    if math.isnan(v) or math.isinf(v):
        return None, True
    return v, True


def to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def parse_time(s: str) -> str:
    """Accept 12:15, 12.15, 1215, 9:30, 12:15:40, 12:15 pm. Return 'HH:MM' or raise ValueError."""
    if s is None:
        raise ValueError("capture time is missing")
    t = str(s).strip().lower()
    if not t:
        raise ValueError("capture time is missing")
    ampm = None
    if t.endswith("am") or t.endswith("pm"):
        ampm = t[-2:]
        t = t[:-2].strip()
    t = t.replace(".", ":")
    if re.fullmatch(r"\d{3,4}", t):
        t = t[:-2] + ":" + t[-2:]
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", t)
    if not m:
        raise ValueError(f"cannot read capture time '{s}' (use HH:MM, 24-hour IST)")
    h, mi = int(m.group(1)), int(m.group(2))
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise ValueError(f"capture time '{s}' is not a valid time")
    return f"{h:02d}:{mi:02d}"


def parse_date(s: str) -> str:
    """Accept YYYY-MM-DD, DD-MM-YYYY, DD/MM/YYYY. Return ISO date or raise ValueError."""
    if s is None or not str(s).strip():
        raise ValueError("date is missing")
    t = str(s).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError(f"cannot read date '{s}' (use YYYY-MM-DD)")


def candles_so_far(capture: str, tf: int, open_hhmm: str = "09:15", close_hhmm: str = "15:30") -> int:
    """Completed candles from the open to the capture time. A forming candle never counts."""
    if tf <= 0:
        return 0
    elapsed = to_minutes(capture) - to_minutes(open_hhmm)
    if elapsed < 0:
        return 0
    total = (to_minutes(close_hhmm) - to_minutes(open_hhmm)) // tf
    return min(elapsed // tf, total)


def now_ist() -> datetime:
    return datetime.now(IST)


def quantile(sorted_vals, q: float):
    """Linear-interpolated quantile of an already sorted list (same as numpy's default)."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def median(vals):
    v = sorted(x for x in vals if x is not None)
    return quantile(v, 0.5) if v else None


def r4(x):
    """Round for the JSON payload. Keeps None as None."""
    if x is None:
        return None
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return None
        return round(x, 4)
    return x
