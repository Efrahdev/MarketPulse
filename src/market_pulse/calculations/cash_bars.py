"""Build Market Pulse cash candles from completed one-minute Kite candles."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from itertools import groupby
from math import isfinite
from typing import Iterable


IST = timezone(timedelta(hours=5, minutes=30))
OPEN = time(9, 15)
CLOSE = time(15, 30)


@dataclass(frozen=True)
class CashBar:
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    vwap: float | None
    missing_minutes: int


def five_minute_cash_bars(rows: Iterable[list], *, through: datetime) -> list[CashBar]:
    """Use the Kite candle start timestamp and only release closed five-minute bars.

    Each row is timestamp, OHLC, and volume for one symbol and session. Gaps
    are surfaced explicitly. A missing minute makes the running VWAP unknown.
    """
    if through.utcoffset() is None:
        raise ValueError("Completion time must have a timezone.")
    through = through.astimezone(IST)
    opening = datetime.combine(through.date(), OPEN, tzinfo=IST)
    closing = datetime.combine(through.date(), CLOSE, tzinfo=IST)
    minutes = {}
    for stamp, op, hi, lo, cl, volume, *_ in rows:
        timestamp = datetime.fromisoformat(stamp)
        if timestamp.utcoffset() is None or timestamp.second or timestamp.microsecond:
            raise ValueError("Kite candles must start on a timezone-aware minute.")
        timestamp = timestamp.astimezone(IST)
        if not opening <= timestamp < closing:
            continue
        values = (op, hi, lo, cl, volume)
        if (not all(isfinite(v) for v in values) or lo <= 0 or volume < 0
                or not lo <= min(op, cl) <= max(op, cl) <= hi or int(volume) != volume):
            raise ValueError(f"Invalid cash candle at {timestamp.isoformat()}.")
        if timestamp in minutes and minutes[timestamp] != values:
            raise ValueError(f"Conflicting cash candles at {timestamp.isoformat()}.")
        minutes[timestamp] = values

    step = timedelta(minutes=5)
    previous_end = opening
    cumulative_volume = weighted = 0
    vwap_complete = True
    output = []
    for start, group in groupby(sorted(minutes), key=lambda stamp: opening + ((stamp - opening) // step) * step):
        end = start + step
        if end > through:
            break
        values = [minutes[stamp] for stamp in group]
        missing = 5 - len(values)
        vwap_complete = vwap_complete and not missing and start == previous_end
        previous_end = end
        volume = sum(int(row[4]) for row in values)
        cumulative_volume += volume
        # Pine's intraday VWAP uses the one-minute typical price (H + L + C) / 3.
        weighted += sum((hi + lo + cl) / 3 * vol for _, hi, lo, cl, vol in values)
        output.append(CashBar(start, values[0][0], max(row[1] for row in values),
                              min(row[2] for row in values), values[-1][3], volume,
                              weighted / cumulative_volume if vwap_complete and cumulative_volume else None,
                              missing))
    return output
