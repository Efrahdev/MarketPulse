"""MAIN open-interest signals on the cash chart's three-minute clock."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from math import ceil

from market_pulse.calculations.pine_indicators import oi_of, ratio
from market_pulse.connectors.kite.history import MINUTE, OPEN, regular_close, session_time

SLOT_MINUTES = 3
SLOT = SLOT_MINUTES * MINUTE
REQUIRED_HITS = {3: 1, 15: 1, 75: 3}
EMA_LENGTH = 750
UNUSUAL_MULTIPLE = 1.5


@dataclass(frozen=True)
class Average:
    count: int = 0
    value: float = 0.0

    def ready(self, length):
        return self.value if self.count >= length else None


@lru_cache(maxsize=1024)
def finish_session(average, values, length):
    """Incorporate completed-session samples once per input revision."""
    count, value = average.count, average.value
    alpha = 2.0 / (length + 1)
    for sample in values:
        count += 1
        value += (sample - value) * (1.0 / count if count <= length else alpha)
    return Average(count, value)


@dataclass(frozen=True)
class Slot:
    delta: int | None
    volume: int | None
    legs: int
    provisional: bool

    def addition_ov(self):
        value = ratio(self.delta, self.volume)
        return value if value is not None and 0 < value <= 100 else None


def leg_changes(prints, prior, opening_total):
    """One slot's or bar's open-interest change summed over its futures legs, moved as one (plan step A3).

    prints: (close, first) per expected leg, close None when the leg did not print. prior: {leg: close} from the
    previous slot or bar of this session, only when that one printed and was accepted; updated in place. A leg's
    change is its close minus that prior close, or minus its own first print here when it has none (the session's
    first bar, or the first after a gap): a move across a gap was not observed and is never put on one candle.

    Returns None when
    - any leg did not print: the combined change cannot be observed. Legs that printed keep their close as the next
      base; the silent leg starts again from its next first print.
    - any leg moves more than a quarter of the previous session's total OI (a bad print): no leg advances, and every
      leg restarts from its next first print, so neither the jump nor the other leg's stale base reaches a candle.
    """
    moves = []
    for role, (close, first) in enumerate(prints):
        if close is None or close <= 0:
            continue
        base = prior.get(role)
        if base is None:
            base = first if first is not None and first > 0 else close
        moves.append((role, close, close - base))
    prior.clear()
    if opening_total and any(abs(change) * 4 > opening_total for _, _, change in moves):
        return None
    prior.update({role: close for role, close, _ in moves})
    if not prints or len(moves) < len(prints):
        return None
    return sum(change for _, _, change in moves)


def aligned_slot(cash, legs, same_day_oi, last_oi, opening_total):
    """One three-minute slot. same_day_oi is the session's {leg: close} base for leg_changes; last_oi keeps each
    leg's last accepted close for the next session's bad-print check."""
    volumes, prints = [], []
    provisional = cash is None or cash.provisional or cash.coverage < cash.expected
    for leg in legs:
        if leg is None or not leg.closed:
            prints.append((None, None))
            continue
        provisional |= leg.provisional
        if leg.volume is not None:
            volumes.append(leg.volume)
        prints.append((oi_of(leg), leg.oi_open))
    delta = leg_changes(prints, same_day_oi, opening_total)
    for role, close in same_day_oi.items():
        last_oi[role] = close
    printed = sum(close is not None and close > 0 for close, _ in prints)
    return Slot(delta, sum(volumes) if volumes else None, printed, provisional or printed < 2 or len(volumes) < 2)


def candle_values(bar, slots, size, need, oi_avg, ov_avg, pd_vwap):
    valid = [slot.delta for slot in slots if slot.delta is not None]
    volumes = [slot.volume for slot in slots if slot.volume is not None]
    ratios = [value for slot in slots if (value := slot.addition_ov()) is not None]
    delta = sum(valid) if valid else None
    volume = sum(volumes) if volumes else None
    steady_hits = sum(x >= oi_avg for x in valid) if oi_avg is not None else None
    unusual_hits = sum(x >= oi_avg * UNUSUAL_MULTIPLE for x in valid) if oi_avg is not None else None
    glow_hits = sum(x >= ov_avg for x in ratios) if ov_avg is not None else None
    outline = unusual_hits is not None and unusual_hits >= need
    addition = delta if delta is not None and delta > 0 else None
    return {
        "delta": delta, "addition": addition, "futuresVolume": volume, "ov": ratio(delta, volume),
        "oiAverage": oi_avg, "ovAverage": ov_avg, "previousVwap": pd_vwap,
        "slots": size, "observedSlots": len(valid), "matchedSlots": sum(slot.legs == 2 for slot in slots),
        "requiredSlots": need, "steadyHits": steady_hits, "unusualHits": unusual_hits, "glowHits": glow_hits,
        "steady": addition is not None and steady_hits is not None and steady_hits >= need,
        "unusual": addition is not None and outline, "outline": outline,
        "glow": addition is not None and glow_hits is not None and glow_hits >= need,
        "provisional": bar.provisional or len(valid) < size or any(slot.provisional for slot in slots),
    }


def main_indicator(cash_slots, futures, schedule, chart_bars, interval, now, *, index=False, ema_length=EMA_LENGTH):
    """Use one aligned slot history for the chart, its averages and event counts."""
    lookups = {key: {bar.time: bar for bar in bars} for key, bars in futures.items()}
    chart_days = defaultdict(list)
    for bar in chart_bars:
        chart_days[bar.time.date()].append(bar)
    last_oi = [None, None]
    avg_oi = avg_reduction = avg_ov = Average()
    baseline_day = pd_vwap = None
    previous = None
    result = {}
    interval_span = interval * MINUTE
    for day_number, (day, cash) in enumerate(groupby(cash_slots, key=lambda bar: bar.time.date())):
        start = session_time(day, OPEN)
        end = session_time(day, regular_close(day))
        completed_session = end <= now
        scheduled = schedule(day)
        near, next_month = (lookups.get(key, {}) for key in scheduled)
        opening_total = sum(value or 0 for value in last_oi)
        same_day_oi = {}
        oi_avg, ov_avg = avg_oi.ready(ema_length), avg_ov.ready(ema_length)
        buckets = defaultdict(list)
        additions, reductions, ratios = [], [], []
        pv = total_volume = 0.0
        cash_by_time = {bar.time: bar for bar in cash if bar.closed}
        for offset in range((min(end, now) - start) // SLOT):
            stamp = start + offset * SLOT
            bar = cash_by_time.get(stamp)
            slot = aligned_slot(bar, (near.get(stamp), next_month.get(stamp)),
                                same_day_oi, last_oi, opening_total)
            if bar is None:
                continue
            bucket = start + ((bar.time - start) // interval_span) * interval_span
            buckets[bucket].append(slot)
            if completed_session and slot.delta is not None:
                if slot.delta > 0:
                    additions.append(slot.delta)
                    if (value := slot.addition_ov()) is not None:
                        ratios.append(value)
                elif slot.delta < 0:
                    reductions.append(-slot.delta)
            weight = slot.volume if index else bar.volume
            if weight:
                pv += (bar.high + bar.low + bar.close) / 3 * weight
                total_volume += weight

        steady = unusual = counted = 0
        for bar in chart_days[day]:
            size = ceil((min(bar.time + interval_span, end) - bar.time) / SLOT)
            need = max(1, ceil(REQUIRED_HITS[interval] * size / (interval // SLOT_MINUTES)))
            slots = buckets.get(bar.time, ()) if bar.closed else ()
            values = candle_values(bar, slots, size, need, oi_avg, ov_avg, pd_vwap)
            steady += values["steady"]
            unusual += values["unusual"]
            counted += bar.closed and oi_avg is not None and values["delta"] is not None
            if bar.closed:
                previous = values
            values.update({"steadyCount": steady, "unusualCount": unusual, "countedCandles": counted,
                           "samples": avg_oi.count, "requiredSamples": ema_length,
                           "oiSeedMean": avg_oi.value if 0 < avg_oi.count < ema_length else None,
                           "reductionAverage": avg_reduction.ready(ema_length),
                           "reductionSeedMean": avg_reduction.value if 0 < avg_reduction.count < ema_length else None,
                           "reductionSamples": avg_reduction.count,
                           "baselineThrough": baseline_day.isoformat() if baseline_day else None,
                           "statusDelta": previous["delta"] if previous else None,
                           "statusVolume": previous["futuresVolume"] if previous else None,
                           "statusOv": previous["ov"] if previous else None})
            result[int(bar.time.timestamp())] = values

        if completed_session:
            if additions:
                avg_oi = finish_session(avg_oi, tuple(additions), ema_length)
                baseline_day = day
            if reductions:
                avg_reduction = finish_session(avg_reduction, tuple(reductions), ema_length)
            if ratios:
                avg_ov = finish_session(avg_ov, tuple(ratios), ema_length)
            if day_number and total_volume:
                pd_vwap = pv / total_volume
    return result
