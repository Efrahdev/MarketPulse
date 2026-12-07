"""Minute aggregation and Pine indicators calculated from Kite candles."""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import groupby
from math import floor, fsum
from statistics import median

from market_pulse.connectors.kite.history import IST, OPEN, regular_close, regular_day, session_time

ONE = timedelta(minutes=1)
IST_OFFSET = 19800
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()


@dataclass
class Bar:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int | None
    oi: int | None
    pv: float | None
    max_child: int | None
    child_time: int | None
    closed: bool
    coverage: int
    expected: int
    provisional: bool
    oi_open: int | None = None


def bucket_start(stamp, interval):
    stamp = stamp.astimezone(IST)
    opening = session_time(stamp.date(), OPEN)
    span = ONE * interval
    return opening + (stamp - opening) // span * span


def aggregate(rows, interval, now, *, futures=False, index_expiry=None, cash_clock=False):
    def close_on(day):
        close = regular_close(day, futures, day == index_expiry)
        return min(close, regular_close(day)) if cash_clock else close

    span = 60 * interval
    sessions = {}

    def session(stamp):
        # Integer seconds instead of per-row timezone conversion: IST has no daylight saving.
        local = int(stamp.timestamp())
        ordinal = (local + IST_OFFSET) // 86400 + EPOCH_ORDINAL
        info = sessions.get(ordinal)
        if info is None:
            day = date.fromordinal(ordinal)
            opening = session_time(day, OPEN)
            closing = session_time(day, close_on(day))
            info = sessions[ordinal] = (regular_day(day), int(opening.timestamp()), int(closing.timestamp()), closing)
        return local, info

    result = []
    group, key, group_close = [], None, None

    def finish():
        bars = group
        stamp = datetime.fromtimestamp(key, IST)
        volumes = [r[5] for r in bars]
        oi = next((r[6] for r in reversed(bars) if r[6] is not None), None)
        oi_open = next((r[6] for r in bars if r[6] and r[6] > 0), None) if cash_clock else None
        end = min(stamp + ONE * interval, group_close)
        expected = (end - stamp) // ONE
        volume = sum(volumes) if all(v is not None for v in volumes) else None
        pv = sum((float(r[2]) + float(r[3]) + float(r[4])) / 3 * r[5]
                 for r in bars) if volume is not None else None
        child = max(bars, key=lambda r: r[5]) if interval > 1 and volume is not None else None
        result.append(Bar(stamp, float(bars[0][1]), max(float(r[2]) for r in bars),
                          min(float(r[3]) for r in bars), float(bars[-1][4]), volume, oi,
                          pv, child[5] if child else None,
                          int(child[0].timestamp()) if child else None,
                          end <= now and all(r[7] for r in bars), len(bars), expected,
                          any(r[8] != "kite_historical" for r in bars), oi_open))

    for row in rows:
        local, (trading, opening, closing, close_time) = session(row[0])
        if not trading or not opening <= local < closing:
            continue
        bucket = opening + (local - opening) // span * span
        if bucket != key:
            if group:
                finish()
            group, key, group_close = [], bucket, close_time
        group.append(row)
    if group:
        finish()
    return result


def mean(values):
    # Float mean, as Pine computes it. statistics.mean uses exact fractions and was
    # about half of the chart's server time.
    return fsum(values) / len(values)


def average(values):
    return mean(values) if values else None


def ratio(x, y):
    return 100 * x / y if x is not None and y else None


def pct(x, y):
    return ratio(x - y, abs(y)) if x is not None and y else None


def pine_round(x, places=0):
    return floor(x * 10 ** places + 0.5) / 10 ** places if x is not None else None


def greater(value, baseline):
    return int(value > baseline) if baseline is not None else None


def oi_of(bar):
    return bar.oi if bar is not None and bar.oi and bar.oi > 0 else None


def leg_stats(price, futures, schedule):
    """Align contract OI prints with the cash bar clock and the ordered expiry legs."""
    lookup = {key: {b.time: b for b in bars} for key, bars in futures.items()}
    previous = {key: {} for key in futures}
    eod = {key: {} for key in futures}
    for key, bars in futures.items():
        last = None
        for b in bars:
            if oi_of(b):
                previous[key][b.time] = last
                eod[key][b.time.date()] = b
                last = b
    last_price = None
    for bar in price:
        day = bar.time.date()
        keys = schedule(day)
        current = [lookup.get(key, {}).get(bar.time) for key in keys]
        current = (current + [None, None])[:2]
        predecessors = [previous.get(key, {}).get(bar.time) for key in keys]
        predecessors = (predecessors + [None, None])[:2]
        yesterday = last_price.time.date() if last_price else None
        if last_price and yesterday == day:
            yesterday = previous_day
        prior_legs = [(eod.get(key, {}).get(yesterday)) for key in (schedule(yesterday) if yesterday else ())]
        prior_legs = (prior_legs + [None, None])[:2]
        if last_price is None or last_price.time.date() != day:
            previous_day = yesterday
        deltas = []
        for b, prior in zip(current, predecessors):
            valid = (last_price is not None and prior is not None
                     and prior.time >= last_price.time and prior.time.date() == last_price.time.date())
            deltas.append(oi_of(b) - oi_of(prior) if valid and oi_of(b) else None)
        yield bar, current, deltas, prior_legs
        if bar.closed:
            last_price = bar


def indicators(price, futures, schedule, interval, *, contract=False):
    """Default settings of Screener 2, Screener 1, OI Addition Tracker and DELTA."""
    confirmed = [b for b in price if b.closed]
    # The screeners load at most 500 chart bars. Chart levels retain the full minute history.
    warmup_from = confirmed[-500].time if len(confirmed) >= 500 else None
    data = []
    sessions = []
    volume_by_slot = defaultdict(lambda: deque(maxlen=20))
    prior_add, prior_red, prior_ov = [], [], []
    fp_history = deque(maxlen=20)
    trackers = deque(maxlen=498)
    last = day = None
    fp_last = fp_legs = None
    fp_cash = 0
    has_session = False
    prev_session = None
    for bar, (near, next_), (d1, d2), (pn, px) in leg_stats(price, futures, schedule):
        date = bar.time.date()
        opening = bar.time.time() == OPEN
        closed = bar.closed
        within_warmup = warmup_from is None or bar.time >= warmup_from
        new = date != day
        if new:
            prev_session = last.time.date() if last else None
            if has_session:
                sessions.append((last.close, day_open, day_high, day_low,
                                 day_pv / vwap_volume if vwap_volume and vwap_ok else None,
                                 pct(total, base)))
                prior_add.extend(today_add)
                prior_red.extend(today_red)
                prior_ov.extend(today_ov)
                fp_history.append(fp_today)
                for slot, value in cumulative.items():
                    volume_by_slot[slot].append(value)
            past_additions = [v for session in fp_history for v in session]
            fp_avg = (mean(past_additions) + median(past_additions)) / 2 if past_additions else None
            avg_add, avg_red, avg_ov = average(prior_add), average(prior_red), average(prior_ov)
            fp_today, today_add, today_red, today_ov = [], [], [], []
            cumulative = {}
            day, day_open, day_high, day_low = date, bar.open, bar.high, bar.low
            day_pv = vwap_volume = cash_volume = fv1 = fv2 = added = reduced = 0
            vwap_ok = opening
            from_open = opening and within_warmup
            base = total = last1 = last2 = None
            rolled = None
            fp_cash = 0
            has_session = False
        updated_high, updated_low = max(day_high, bar.high), min(day_low, bar.low)
        day_high, day_low = updated_high, updated_low
        if bar.pv is not None:
            day_pv += bar.pv
            vwap_volume += bar.volume
        elif bar.volume is None:
            vwap_ok = False
        if bar.closed and bar.coverage != bar.expected and not contract:
            vwap_ok = False
        cash_volume += bar.volume or 0

        n1, n2 = oi_of(near), oi_of(next_)
        p1, p2 = oi_of(pn), oi_of(px)
        current_keys = schedule(date)
        earlier_date = prev_session
        earlier_keys = schedule(earlier_date) if earlier_date else current_keys
        day_roll = bool(len(current_keys) > 1 and len(earlier_keys) > 1
                        and current_keys[0] == earlier_keys[1] and current_keys[0] != earlier_keys[0])
        roll_bar = new and day_roll
        if len(current_keys) > 1 and base is None and all((n1, n2, p1, p2)):
            rolled = day_roll
            # Explicit maturities take precedence over a price/size heuristic for identifying a roll.
            base = p2 if rolled else p1 + p2
        if n1 is not None:
            last1 = n1
        if n2 is not None:
            last2 = n2
        raw_oi = bar.oi if contract else n1 + n2 if n1 is not None and n2 is not None else None
        if base:
            total = last1 if rolled else last1 + last2 if last1 is not None and last2 is not None else None
        v1, v2 = near.volume if near else None, next_.volume if next_ else None
        fv1 += v1 or 0
        fv2 += v2 or 0
        fvol = v1 if roll_bar else v1 + v2 if v1 is not None and v2 is not None else None
        delta = n1 - p2 if roll_bar and n1 and p2 else (
            d1 + d2 if d1 is not None and d2 is not None and not roll_bar else None)
        ov = ratio(delta, fvol)
        if ov is not None and abs(ov) > 100:
            ov = None
        day_delta = total - base if base is not None and total is not None else None
        day_fvol = fv1 if rolled else fv1 + fv2
        slot = bar.time.time()
        same_slot = volume_by_slot[slot]
        rvol = ratio(cash_volume, mean(same_slot)) if from_open and len(same_slot) >= 5 else None
        prev_close, _, prev_high, prev_low, prev_vwap, prev_oi = sessions[-1] if sessions else (None,) * 6
        vwap = day_pv / vwap_volume if vwap_volume and vwap_ok else None
        if delta is not None and within_warmup and closed:
            added += int(delta > avg_add) if avg_add is not None else 0
            reduced += int(-delta > avg_red) if avg_red is not None else 0
            if not roll_bar and delta > 0:
                today_add.append(delta)
                if ov is not None:
                    today_ov.append(ov)
            if not roll_bar and delta < 0:
                today_red.append(-delta)
        if closed and from_open:
            cumulative[slot] = cash_volume
        valid_delta = delta if ov is not None else None
        child = ratio(bar.max_child, bar.volume) if bar.coverage == bar.expected else None
        screener = {}
        first = {}
        tracker = {}
        if closed:
            screener = {
                "Price %": pine_round(pct(bar.close, prev_close)), "OI %": pine_round(pct(total, base)),
                "RVOL %": pine_round(rvol), "OI added %": pine_round(ratio(max(delta, 0), avg_add)) if delta is not None else None,
                "OI reduced %": pine_round(ratio(max(-delta, 0), avg_red)) if delta is not None else None,
                "Above PD VWAP": greater(bar.close, prev_vwap), "Above PD high": greater(bar.close, prev_high),
                "Above PD low": greater(bar.close, prev_low), "OI added bars": added if avg_add is not None else None,
                "OI reduced bars": reduced if avg_red is not None else None, "Avg OI added (k)": pine_round(avg_add / 1000, 1) if avg_add else None,
                "OV % of avg": pine_round(ratio(ov, avg_ov)), "ΔOI (k)": pine_round(delta / 1000, 1) if delta is not None else None,
                "Close": pine_round(bar.close, 2), "Volume": bar.volume,
                "Scan ID": int(bar.time.strftime("%y%m%d%H%M") + f"{interval:02d}"),
                "Day open": pine_round(day_open, 2), "Candle high": pine_round(bar.high, 2),
                "Candle low": pine_round(bar.low, 2), "Day high": pine_round(day_high, 2), "Day low": pine_round(day_low, 2),
                "VWAP": vwap, "Fut volume": fvol, "Fut close": pine_round(near.close, 2) if near else None,
                "Near OI": n1, "Next OI": n2, "Near ΔOI": d1 if not roll_bar else None,
                "Next ΔOI": d2 if not roll_bar else None, "Near fut volume": v1, "Next fut volume": v2,
                "OV ratio %": pine_round(ov, 2), "Avg OV ratio %": pine_round(avg_ov, 2), "Day ΔOI": day_delta,
                "Day fut volume": day_fvol if base else None, "OV % futures": pine_round(ratio(day_delta, day_fvol), 2),
                "OV % cash": pine_round(ratio(day_delta, cash_volume), 2), "Day cash volume": cash_volume,
                "PD close": pine_round(prev_close, 2), "PD VWAP": pine_round(prev_vwap, 2),
                "PD high": pine_round(prev_high, 2), "PD low": pine_round(prev_low, 2),
                "Avg OI reduced (k)": pine_round(avg_red / 1000, 1) if avg_red else None,
                "Roll day": int(rolled) if rolled is not None else None, "ΔOI valid": int(delta is not None),
                "Candle open": pine_round(bar.open, 2),
            }
            previous = list(trackers)
            recent = previous[-497:]
            avg_sample = [r for r in recent if r[1] is not None and r[1] > 0 and not r[4]]
            # One pass over the stored slot clock; both windows keep their last 20 same-slot volumes.
            first_recent = len(previous) - len(recent)
            slot_matches = [(i, r[0].volume) for i, r in enumerate(previous) if r[5] == slot and r[0].volume is not None]
            slot_sample = [v for i, v in slot_matches if i >= first_recent][-20:]
            tracker_slots = [v for _, v in slot_matches][-20:]
            first = {
                "PD OI added %": prev_oi, "PD open to close %": pct(prev_close, sessions[-1][1]) if sessions else None,
                "3-day close to close %": pct(prev_close, sessions[-4][0]) if len(sessions) >= 4 else None,
                "Rel volume %": ratio(bar.volume, mean(slot_sample)) if len(slot_sample) >= 5 and bar.volume else None,
                "Today's change %": pct(bar.close, day_open) if from_open else None,
                "ΔOI % of avg": ratio(valid_delta, average([r[1] for r in avg_sample])),
                "OV % of avg": ratio(ov, average([r[2] for r in avg_sample])),
                "Child %": child, "ΔOI": valid_delta, "Avg ΔOI": average([r[1] for r in avg_sample]),
            }
            trackers.append((bar, valid_delta, ov, bar.close > bar.open, roll_bar, slot))
            prior, checked = list(trackers)[:-10], list(trackers)[-10:]
            ref = [r for r in prior if r[1] is not None and r[1] > 0 and not r[4]]
            valid = [r for r in checked if r[1] is not None]
            plus = [r for r in valid if r[1] > 0]
            ref_d, ref_o = average([r[1] for r in ref]), average([r[2] for r in ref])
            top_d = max(plus, key=lambda r: r[1], default=None)
            top_o = max(plus, key=lambda r: r[2], default=None)
            tracker = {
                "Bars checked": len(checked), "Valid bars": len(valid), "OI-added bars": len(plus) if valid else None,
                "ΔOI above avg %": ratio(sum(r[1] > ref_d for r in plus), len(plus)) if ref_d else None,
                "OV above avg %": ratio(sum(r[2] > ref_o for r in plus), len(plus)) if ref_o else None,
                "Green % of OI-added bars": ratio(sum(r[3] for r in plus), len(plus)),
                "Highest ΔOI % of avg": ratio(top_d[1], ref_d) if top_d else None,
                "Highest OV % of avg": ratio(top_o[2], ref_o) if top_o else None,
                "Candle time": int(bar.time.strftime("%y%m%d%H%M")),
                "Largest ΔOI": top_d[1] if top_d else None, "Largest OV %": top_o[2] if top_o else None,
                "Largest ΔOI time": top_d[0].time.isoformat() if top_d else None,
                "Largest OV time": top_o[0].time.isoformat() if top_o else None,
                "Avg ΔOI": ref_d, "Avg OV ratio %": ref_o, "Avg count": len(ref),
                "Rel volume %": ratio(bar.volume, mean(tracker_slots)) if len(tracker_slots) >= 5 else None,
                "RVOL reference candles": len(tracker_slots), "RVOL reference volume": average(tracker_slots),
                "PD OI added %": prev_oi, "PD open to close %": first["PD open to close %"],
                "Child %": child, "Child time": bar.child_time,
                "Child coverage %": 100 if child is not None else None,
            }
        fp_span = fp_cash + bar.volume if fp_cash is not None and bar.volume is not None else None
        fp_delta = None
        if raw_oi is not None and fp_last is not None and fp_legs == current_keys:
            fp_delta = raw_oi - fp_last
            if abs(fp_delta) > fp_last * 0.25:
                fp_delta = None
        footprint = {
            "OI change": fp_delta if fp_delta is not None and fp_delta > 0 else None,
            "Avg addition": fp_avg, "ΔOI % of avg": ratio(fp_delta, fp_avg),
            "ΔOI ÷ cash vol %": ratio(fp_delta, fp_span), "ΔOI": fp_delta,
            "Cash volume (ratio window)": fp_span if n1 is not None else None,
            "Total OI (near + next)": raw_oi, "Net delta": None, "Net delta ÷ volume %": None,
        }
        if closed:
            fp_cash = 0 if raw_oi is not None else fp_span
            if n1 is not None:
                fp_last, fp_legs = raw_oi, current_keys
            if fp_delta is not None and fp_delta > 0:
                fp_today.append(fp_delta)
            last, has_session = bar, True
        candle = {"time": int(bar.time.timestamp()), "open": bar.open, "high": bar.high, "low": bar.low,
                  "close": bar.close, "volume": bar.volume, "closed": closed,
                  "provisional": bar.provisional, "minutes": bar.coverage, "expected": bar.expected,
                  "oi": raw_oi, "doi": fp_delta if contract else delta, "vwap": vwap, "pdVwap": prev_vwap, "pdHigh": prev_high,
                  "pdLow": prev_low, "avgAddition": fp_avg, "screener": screener if not contract else {},
                  "first": first if not contract else {}, "tracker": tracker if not contract else {},
                  "footprint": footprint, "fpDoi": fp_delta}
        if not contract:
            candle["footprintTest"] = {**{k: v for k, v in screener.items() if k != "Candle open"},
                                       **dict.fromkeys(("Buy volume", "Sell volume", "Delta", "Delta %",
                                                       "Day delta", "Day delta %", "POC", "VAH", "VAL",
                                                       "Footprint cover %"))}
        data.append(candle)
    return data
