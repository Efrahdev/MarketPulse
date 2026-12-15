"""The native Zerodha input for Pulse, Sectors, Stocks, and the expiry-cycle Scan."""
from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from threading import Lock
import json
import hashlib
from uuid import uuid4

import duckdb
from statistics import fmean, mean, median

from market_pulse.admission import ADMISSION
from market_pulse.calculations.breadth_scan import rank_scan
from market_pulse.calculations.oic import settings as oic_settings, walk, zones_of
from market_pulse.calculations.pine_indicators import pct
from market_pulse.connectors.kite import history
from market_pulse.nse.common import cfg as strategy_settings
from market_pulse.nse.intraday import steady_buildup
from market_pulse.nse.readings import daily_readings
from market_pulse.revisions import REVISIONS
from market_pulse.taxonomy import UNMAPPED, nse_industries

ROOT = history.collector.ROOT
INDEX = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"}
INTERVAL = 15
UNCLASSIFIED = UNMAPPED   # one label for "no classification" (market_pulse.taxonomy)


def reference():
    industries = nse_industries()
    with (ROOT / "config/stock_reference.csv").open(newline="", encoding="utf-8-sig") as file:
        return {
            row["symbol"]: (row["company"], *industries.get(
                row["industry_code"], (UNCLASSIFIED, UNCLASSIFIED)
            ))
            for row in csv.DictReader(file)
        }


@lru_cache(maxsize=1)
def rules():
    return json.loads((ROOT / "config/dashboard_rules.json").read_text(encoding="utf-8-sig"))


@lru_cache(maxsize=1)
def configured_symbols():
    return json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))["stocks"]


def watchlist(instruments, only=()):
    groups = {}
    for row in instruments:
        groups.setdefault(row["underlying"], []).append(row)
    if not groups:
        for symbol in only or (*INDEX, *configured_symbols()):
            trading_symbol = INDEX.get(symbol, symbol)
            groups[symbol] = [{"id": "NSE:" + trading_symbol, "symbol": trading_symbol, "expiry": None}]
    result = []
    classifications = reference()
    for symbol, items in sorted(groups.items()):
        cash = next((r for r in items if not r["expiry"]), None)
        company, sector, industry = classifications.get(symbol, ("", UNCLASSIFIED, UNCLASSIFIED))
        result.append({"symbol": symbol, "company": company, "sector": sector, "industry": industry,
                       "benchmark": symbol in INDEX, "cash": cash["id"] if cash else None,
                       "instrument": (cash or items[0])["id"], "instruments": items,
                       "resolved": bool(instruments)})
    return result


def available_table(db, name):
    return bool(db.execute("""SELECT count(*) FROM information_schema.tables
                              WHERE table_schema='market' AND table_name=?""", [name]).fetchone()[0])


def delivery_data(db, through, symbols):
    known = {}
    if available_table(db, "delivery_pct"):
        for day, symbol, pct_value in db.execute("""
            SELECT p.trade_date, m.nse_symbol, p.pct
            FROM market.delivery_pct p JOIN market.delivery_symbol_map m ON p.symbol=m.source_symbol
            WHERE p.trade_date <= ? AND m.nse_symbol IN (SELECT unnest(?::VARCHAR[]))
        """, [through, symbols]).fetchall():
            known[day, symbol] = {"dp": float(pct_value), "dq": None}
    if available_table(db, "nse_delivery_observations"):
        for day, symbol, dq, dp in db.execute("""
            SELECT trade_date, symbol, delivery_qty, delivery_pct
            FROM market.nse_delivery_observations
            WHERE trade_date <= ? AND symbol IN (SELECT unnest(?::VARCHAR[]))
            QUALIFY row_number() OVER (
                PARTITION BY trade_date, symbol ORDER BY received_at DESC, file_sha DESC)=1
        """, [through, symbols]).fetchall():
            known[day, symbol] = {"dp": float(dp), "dq": dq, "uploaded": True}
    return known


def available_dates(db, now):
    stored = db.execute("""
        SELECT DISTINCT CAST(timezone('Asia/Kolkata', bar_start) AS DATE) FROM market.bars_1m
        WHERE bar_start < ?
    """, [now]).fetchall()
    dates = {r[0] for r in stored if history.regular_day(r[0])}
    for name in ("delivery_sessions", "nse_delivery_files"):
        if available_table(db, name):
            dates.update(r[0] for r in db.execute(f"SELECT DISTINCT trade_date FROM market.{name}").fetchall())
    return sorted({now.date(), *(day for day in dates if day <= now.date())}, reverse=True)


@dataclass(frozen=True, slots=True)
class Candle:
    slot: int
    open: float
    close: float
    high: float
    low: float
    volume: int | None
    oi: int | None
    weighted: float | None
    minutes: int
    historical: bool


BUCKET_SQL = f"""
        WITH preferred AS (
            SELECT instrument_id, bar_start, open, high, low, close, volume, open_interest, source, closed
            FROM market.bars_1m
            WHERE bar_start >= ? AND bar_start < ? AND instrument_id IN (SELECT unnest(?::VARCHAR[]))
            {history.PREFERRED_CANDLES}
        ), buckets AS (
            SELECT instrument_id, (epoch(bar_start)::BIGINT + 19800) // 900 AS quarter,
                   arg_min(open, bar_start)::DOUBLE AS o, arg_max(close, bar_start)::DOUBLE AS c,
                   max(high)::DOUBLE AS h, min(low)::DOUBLE AS l,
                   CASE WHEN count(volume)=count(*) THEN sum(volume)::BIGINT END AS v,
                   arg_max(open_interest, bar_start) AS oi,
                   CASE WHEN count(volume)=count(*) THEN sum((high + low + close)::DOUBLE / 3 * volume) END AS weighted,
                   count(*) AS minutes, bool_and(source='kite_historical') AS historical
            FROM preferred WHERE closed GROUP BY instrument_id, quarter
        )
        SELECT instrument_id, DATE '1970-01-01' + (quarter // 96)::INTEGER AS day,
               quarter % 96 - 37 AS slot, o, c, h, l, v, oi, weighted, minutes, historical
        FROM buckets WHERE quarter % 96 BETWEEN 37 AND 62 ORDER BY instrument_id, quarter
    """


def read_buckets(db, ids, start, cutoff, *, cache_file=None, signature=None):
    if not ids:
        return {}
    params = [start, cutoff, ids]
    rows = None
    if cache_file is not None:
        try:
            if cache_file.exists():
                metadata = db.execute("SELECT value FROM parquet_kv_metadata(?) WHERE key='signature'",
                                      [str(cache_file)]).fetchone()
                if metadata and metadata[0].decode() == signature:
                    rows = db.read_parquet(str(cache_file)).order("instrument_id, day, slot").fetchall()
            if rows is None:
                pending = cache_file.with_name(f"{cache_file.stem}.{uuid4().hex}.part")
                try:
                    db.execute(f"COPY ({BUCKET_SQL}) TO ? (FORMAT parquet, KV_METADATA {{signature: '{signature}'}})",
                               [*params, str(pending)])
                    pending.replace(cache_file)
                    rows = db.read_parquet(str(cache_file)).order("instrument_id, day, slot").fetchall()
                finally:
                    pending.unlink(missing_ok=True)
        except (OSError, duckdb.Error, UnicodeError):
            pass
    if rows is None:
        rows = db.execute(BUCKET_SQL, params).fetchall()
    result = defaultdict(list)
    for instrument, day, *fields in rows:
        if history.regular_day(day):
            result[instrument, day].append(Candle(*fields))
    return result


class MarketHistory:
    """Share completed sessions between current market-wide reads in this server.

    Sessions before today are read (or loaded from the parquet cache) once, then reused until Kite history
    changes one of them (revisions.REVISIONS, latency plan Phase 2). The full hash of every stored minute,
    which used to run on every build, now runs only when the cache is filled: at the first build of the
    process, on a new day, and after a correction to an earlier session. It still guards the parquet file,
    which outlives the process."""
    def __init__(self, cache_file=None):
        self.cache_file = cache_file
        self.lock = Lock()
        self.key = None
        self.buckets = {}
        self.checks = 0  # times the full hash ran (tests and timings)

    def read(self, db, ids, start, session, cutoff, counters=None):
        """`counters`: REVISIONS.frozen(), taken before the caller's read transaction began (revisions.py).
        None (tests, scripts) takes them now."""
        counters = counters or REVISIONS.frozen()
        past_revision = counters.history_through((session - timedelta(days=1)).date())
        key = (tuple(ids), start, session, past_revision)
        with self.lock:
            if self.key != key:
                # Corrections to older rows must invalidate the archive even after a newer backfill.
                revision = db.execute("""
                    SELECT count(*), bit_xor(hash(instrument_id, bar_start, open, high, low, close,
                                                  volume, open_interest, source, closed, last_observed_at))
                    FROM market.bars_1m
                    WHERE bar_start >= ? AND bar_start < ?
                """, [start, session]).fetchone()
                self.checks += 1
                signature = hashlib.sha256((BUCKET_SQL + repr((tuple(ids), start, session, revision))).encode()).hexdigest()
                self.buckets = read_buckets(db, ids, start, session, cache_file=self.cache_file, signature=signature)
                self.key = key
            previous = self.buckets
        return previous | (read_buckets(db, ids, session, cutoff) if cutoff > session else {})

    def read_past(self, db, ids, start, end, kept_start, session, counters=None):
        """Buckets in [start, end) for a day before today (end <= session, both IST midnights).

        The same kept sessions today's board uses ([kept_start, session), see read): a past day used to read
        its 100 days of minutes again on every build (8 to 15 s of SQL on 7 Dec 2026). Only the sessions
        older than the kept ones, [start, kept_start), are read from the table. Same rows, same source rule:
        tests/test_dashboard_dates.py compares the products with a direct read."""
        kept = self.read(db, ids, kept_start, session, session, counters)
        first, last = start.date(), end.date()
        result = {key: bars for key, bars in kept.items() if first <= key[1] < last}
        if start < kept_start:
            result.update(read_buckets(db, ids, start, min(kept_start, end)))
        return result


def clock_minutes(value):
    return value.hour * 60 + value.minute


@lru_cache(maxsize=8192)
def slot_end(day, slot, *, future=False):
    regular_end = history.regular_close(day, future)
    minutes = min(555 + (slot + 1) * INTERVAL, clock_minutes(regular_end))
    return history.session_time(day, time(minutes // 60, minutes % 60))


def date_month(day, shift=0):
    year, month = divmod(day.year * 12 + day.month - 1 + shift, 12)
    return year, month + 1


def turnover_window(day, expiries):
    """Match the legacy five-session expiry buffer and first session after expiry."""
    for expiry in expiries:
        if abs((expiry - day).days) > 14:
            continue
        lower, upper = sorted((day, expiry))
        days = sum(history.regular_day(lower + timedelta(days=i)) for i in range((upper - lower).days))
        if expiry >= day and days <= 5 or expiry < day and days == 1:
            return True
    return False


def daily_contracts(day, contracts):
    by_month = {(expiry.year, expiry.month): (key, expiry) for key, expiry in contracts}
    current = date_month(day)
    expiry = by_month.get(current, ("", history.monthly_expiry(*current)))[1]
    distance = int(day > expiry)
    return tuple(by_month.get(date_month(day, distance + j), (None, None))[0] for j in (0, 1))


def combined_oi(levels):
    return sum(levels) if all(level is not None and level > 0 for level in levels) else None


CLOSE_KEY = "close"  # volumes[CLOSE_KEY]: each finished session's whole-day cash volume
BUCKETS_KEY = "buckets"  # volumes[BUCKETS_KEY]: each earlier session's whole buckets, a tuple of volumes by slot


def expected_slots(day):
    """15-minute cash slots in the session (25 from 7 Dec 2026, 24 while cash closed at 15:15)."""
    return (clock_minutes(history.regular_close(day)) - 555) // INTERVAL


RVOL_CONTRACTS = (1, 2)


def rvol_contract():
    """Which RVOL contract the dashboard computes: config/dashboard_rules.json "rvol_contract", 1 when absent.

    1 (the current metric, unchanged): a day's newest bucket counts by the minute even when its slot has ended
    or the session is over, and a short bucket's reference takes the previous slot from volumes[slot - 1], which
    by then already holds this session's own volume through that slot.
    2 (15 Dec 2026, opt-in, see docs/changelog.md): only the forming bucket of the live session counts by the
    minute; a short bucket anywhere else is a gap and stays blank; the reference holds earlier sessions only.
    Any other value reads as 1, so a typo never changes the metric. Restart the app after editing."""
    value = rules().get("rvol_contract", 1)
    return value if type(value) is int and value in RVOL_CONTRACTS else 1


def rvol_reference(volumes, slot, minutes, last, own=False):
    """The usual cumulative cash volume by this minute of the session: the mean of up to 20 earlier sessions.

    volumes[slot] holds each earlier session's volume from 09:15 to the end of that slot (whole buckets
    only). A bucket with `minutes` of its 15 so far is compared with the volume through the previous slot
    plus that share of the slot's usual volume (linear within the slot). The last slot of the day falls
    back to whole-day volumes (volumes[CLOSE_KEY]) while fewer than 5 sessions have it: the 15:15-15:30
    slot did not exist before the 7 Dec 2026 closing-time change. None when fewer than 5 sessions.
    `own` (contract 2): volumes[slot - 1] already ends with this session's own value; leave it out."""
    end = volumes.get(slot, [])[-20:]
    if len(end) < 5 and last:
        end = volumes.get(CLOSE_KEY, [])[-20:]
    if len(end) < 5:
        return None
    usual_end = fmean(end)
    if minutes >= INTERVAL:
        return usual_end or None
    before = volumes.get(slot - 1, []) if slot > 0 else []
    before = (before[:-1] if own else before)[-20:]
    if slot > 0 and len(before) < 5:
        return None
    usual_before = fmean(before) if before else 0
    usual = usual_before + max(0.0, usual_end - usual_before) * minutes / INTERVAL
    return usual or None


def session_buckets(bars):
    """One session's whole 15-minute buckets (all 15 minutes, volume known) as a tuple by slot; None where not."""
    whole = {b.slot: b.volume for b in bars if b.minutes == INTERVAL and b.volume is not None}
    return tuple(whole.get(slot) for slot in range(max(whole) + 1)) if whole else ()


def rvol_recovered(records, seen, slot, minutes):
    """The usual volume of the buckets a gap left today, for RVOL after the gap (15 Dec 2026, owner's brief).

    Used only where the legacy RVOL is blank because an earlier bucket of today is missing, short or of unknown
    volume while this scan's own bucket is valid. `seen` maps slot -> volume for today's whole buckets before this
    one; this bucket has `minutes` of its 15. Coverage-matched: only earlier sessions in which every one of those
    buckets and this one is whole count (the same sessions for every bucket, as the legacy cumulative reference
    takes only sessions whole from 09:15), at most the newest 20, and each contributes its own volume in exactly
    today's buckets (this one by the minute). `records` holds earlier sessions only (session_buckets, appended
    after each session's walk), never today. None when fewer than 5 sessions qualify; the missing bucket itself is
    never given a value."""
    need = (*seen, slot)
    matched = [r for r in records if all(b < len(r) and r[b] is not None for b in need)][-20:]
    if len(matched) < 5:
        return None
    share = min(minutes, INTERVAL) / INTERVAL
    usual = fmean(sum(r[b] for b in seen) + r[slot] * share for r in matched)
    return usual or None


def covered_volume(bars, last_slot):
    coverage = {b.slot for b in bars}
    if last_slot >= 0 and coverage.issuperset(range(last_slot + 1)) and all(b.volume is not None for b in bars):
        return sum(b.volume for b in bars)
    return None


def group_stat(rows, previous=None):
    prices = [r["change"] for r in rows if r["change"] is not None]
    oi = [r["oiPct"] for r in rows if r["oiPct"] is not None]
    volumes = [r["rvol"] for r in rows if r["rvol"] is not None]
    vwaps = [r for r in rows if r["pdVwap"] is not None and r["price"] is not None]
    up, down = sum(p > 0 for p in prices), sum(p < 0 for p in prices)
    centre, oi_med = (median(v) if v else None for v in (prices, oi))
    config = rules()
    share = config["score_breadth_share"]
    signal = None
    if prices:
        direction = int(centre > 0 and up / len(prices) >= share) - int(centre < 0 and down / len(prices) >= share)
        high = oi_med is not None and oi_med >= config["score_oi_high_pct"]
        rising = (oi_med is not None and previous is not None and previous["oi"] is not None
                  and oi_med - previous["oi"] >= config["score_oi_rise_pp"])
        signal = direction * (2 if high or rising else 1)
    return {"total": len(rows), "observed": sum(r["price"] is not None for r in rows),
            "comparable": len(prices), "up": up, "down": down, "flat": len(prices) - up - down,
            "median": centre, "oi": oi_med, "oiCount": len(oi), "rvol": median(volumes) if volumes else None,
            "vwapAbove": sum(r["price"] > r["pdVwap"] for r in vwaps), "vwapCount": len(vwaps),
            "signal": signal}


SLOT_QUERY = """
    WITH buckets AS (
        SELECT DISTINCT epoch_ms(b.bar_start) // 900000 AS quarter
        FROM market.bars_1m b JOIN market.instruments i USING (instrument_id)
        WHERE b.closed AND i.exchange='NSE' AND b.bar_start >= ? AND b.bar_start < ?
    ), local AS (
        SELECT timezone('Asia/Kolkata', to_timestamp(quarter * 900)) AS t FROM buckets
    ), slots AS (
        SELECT t::DATE AS day, (hour(t) * 60 + minute(t) - 555) // 15 AS slot FROM local
    )
    SELECT day, slot FROM slots WHERE slot BETWEEN 0 AND 24 ORDER BY day DESC, slot
"""
EARLIEST = datetime(1970, 1, 2, tzinfo=history.IST)


def slot_rows(db, begin, end):
    """(day, slot) for every 15-minute cash slot holding a closed NSE minute in [begin, end)."""
    return db.execute(SLOT_QUERY, [begin, end]).fetchall()


class SlotIndex:
    """The /api/meta slot list without scanning every stored minute on each call.

    Days before today are read once and kept. They are read again only when something could have changed
    them: a new day, a nightly revision, or a Kite history change to a session before today
    (revisions.REVISIONS; the live collector writes only the current minutes). Today is always read
    fresh, and that read touches only today's rows."""

    def __init__(self):
        self.lock = Lock()
        self.key = None
        self.past = []

    def rows(self, db, now, revision=0, counters=None):
        midnight = history.session_time(now.date(), time.min)
        counters = counters or REVISIONS.frozen()
        key = (now.date(), revision, counters.history_through(now.date() - timedelta(days=1)))
        with self.lock:
            if key != self.key:
                self.past, self.key = slot_rows(db, EARLIEST, midnight), key
            past = self.past
        return slot_rows(db, midnight, now) + past if now > midnight else past


def official_daily(db, names, day, slot=None):
    """NSE end-of-day rows for the 110 days to `day`, with uploaded delivery reports laid over them.

    Shared by DashboardData and DailyData so both read the same official rows."""
    delivery = delivery_data(db, day, names)
    eod, expiries = daily_readings(db, names, day - timedelta(days=110), day)
    current = day.isoformat()
    sessions = set()
    for sym, days in eod.items():
        for stamp, row in list(days.items()):
            if stamp == current and slot is not None:
                del days[stamp]
                continue
            session = date.fromisoformat(stamp)
            sessions.add(session)
            observed = delivery.get((session, sym), {})
            for metric in ("dp", "dq"):
                if (row.get(metric) is None or observed.get("uploaded")) and observed.get(metric) is not None:
                    row[metric] = observed[metric]
            if row.get("dp") is not None:
                delivery[session, sym] = {key: row.get(key) for key in ("dp", "dq")}
    return eod, expiries, delivery, sessions


def copy_state(state):
    """A copy of one stock's running values that later sessions can change without touching the original."""
    (last_close, last_high, last_low, last_vwap, last_oi, last_keys, ranked_additions, ranked_reductions,
     prior_ov, volumes, closes) = state
    # Only the outer lists grow; the per-session lists inside them are never changed after they are added.
    return (last_close, last_high, last_low, last_vwap, last_oi, last_keys, ranked_additions[:],
            ranked_reductions[:], prior_ov[:], defaultdict(list, {k: v[:] for k, v in volumes.items()}), closes[:])


class PastFold:
    """Every earlier session's results for today's market-wide board, kept between builds (latency plan Phase 3).

    DashboardData walks up to 100 sessions per stock in order, carrying running values (previous close,
    OI, volume and addition averages ...) from one session to the next. Only today changes during the
    session, so the walk over the earlier sessions is done once and kept: each stock's running values on
    reaching today, and everything the walk wrote for earlier sessions. A build then walks today only.

    The kept walk is reused only when everything it read is unchanged: the change counters for earlier
    sessions, NSE end-of-day data, delivery uploads and instruments (revisions.py), the stock list, the
    futures contracts, the session list, expiries, roll days and cycle start. Anything else rebuilds it.
    Nothing a later step writes reaches the kept copy: containers are copied on the way out, and the
    entries inside them (one per stock and session) are never changed after they are written.
    tests/test_phase3.py compares every product with and without it."""

    def __init__(self):
        self.lock = Lock()
        self.key = None
        self.kept = None
        self.hits = self.misses = 0

    def keep(self, data, key):
        today = data.day
        stamp = today.isoformat()
        kept = {
            "states": data.past_states,
            "eod": {sym: {k: v for k, v in rows.items() if k != stamp} for sym, rows in data.eod.items()},
            "candles": {k: dict(v) for k, v in data.candles.items() if k != stamp},
            "yardsticks": {k: dict(v) for k, v in data.yardsticks.items() if k != stamp},
            "points": {sym: {k: v for k, v in days.items() if k != stamp} for sym, days in data.points.items()},
            "intraday": {k: v for k, v in data.intraday.items() if k[1] != today},
            "rolls": {r for r in data.rolls if r != stamp},
        }
        with self.lock:
            self.key, self.kept = key, kept
            self.misses += 1

    def resume(self, data, key, buckets, contracts):
        with self.lock:
            if key != self.key:
                return False
            kept = self.kept
            self.hits += 1
        today = data.day
        for sym, rows in kept["eod"].items():
            data.eod[sym].update(rows)
        data.candles = defaultdict(dict, {k: dict(v) for k, v in kept["candles"].items()})
        data.yardsticks = defaultdict(dict, {k: dict(v) for k, v in kept["yardsticks"].items()})
        data.points = {sym: dict(days) for sym, days in kept["points"].items()}
        data.intraday = dict(kept["intraday"])
        data.rolls |= kept["rolls"]
        days = [d for d in data.days if d >= today]
        for item in data.items:
            sym = item["symbol"]
            ADMISSION.pause()
            data.fill_stock(item, buckets, contracts[sym], state=kept["states"][sym], days=days)
        return True


class DailyData:
    """End-of-day inputs only, for Momentum and the daily OIC (/api/momentum, /api/oic_daily).

    Both read nothing but official NSE rows (momentum.official_rows), so they skip the 100 days of minute
    history that DashboardData builds. tests/test_dashboard_migration.py checks both give identical replies."""

    def __init__(self, db, listing, day, now, symbols=()):
        self.day = day
        self.now = now
        self.items = [i for i in listing if not symbols or i["symbol"] in symbols]
        self.eod, _, _, _ = official_daily(db, [i["symbol"] for i in self.items], day)


class DashboardData:
    def __init__(self, db, listing, day, now, slot=None, symbols=(), *, include_open_slot=False, overview=False, compact_history=False, market_history=None, counters=None, past_fold=None):
        self.day = day
        # Change counters taken before the read transaction began (revisions.py); None: take them now.
        self.counters = counters or REVISIONS.frozen()
        self.now = now
        self.compact_history = compact_history
        self.slot = slot
        self.include_open_slot = include_open_slot and slot is None and day == now.date()
        self.items = [i for i in listing if not symbols or i["symbol"] in symbols]
        names = [i["symbol"] for i in self.items]
        self.eod, official_expiries, self.delivery, official_sessions = official_daily(db, names, day, slot)
        self.delivery_history = defaultdict(list)
        for (session, symbol), observation in sorted(self.delivery.items()):
            if session < day:
                self.delivery_history[symbol].append(observation["dp"])
        self.candles = defaultdict(dict)
        self.yardsticks = defaultdict(dict)
        self.intraday = {}
        self.points = {}
        self.rolls = set()
        first_day = day if overview else day - timedelta(days=100)
        start = history.session_time(first_day, history.OPEN if overview else time.min)
        end = min(now, history.session_time(day + timedelta(days=1), time.min))
        ids = {r["id"] for item in self.items for r in item["instruments"] if item["resolved"]}
        contracts = defaultdict(list)
        if ids:
            for key, symbol, expiry in db.execute("""
                SELECT i.instrument_id, u.underlying, i.expiry FROM market.instruments i
                JOIN market.instrument_underlying u USING (instrument_id)
                WHERE i.expiry IS NOT NULL AND u.underlying IN (SELECT unnest(?::VARCHAR[]))
                ORDER BY i.expiry
            """, [names]).fetchall():
                ids.add(key)
                contracts[symbol].append((key, expiry))
        self.expiries = official_expiries | {d for legs in contracts.values() for _, d in legs}
        if market_history is not None and compact_history and not overview and day == now.date() and not symbols:
            data = market_history.read(db, sorted(ids), start, history.session_time(day, time.min), end, self.counters)
        elif market_history is not None and not overview and day < now.date() and not symbols:
            # an earlier day (the date menu, a past scan): from the sessions kept for today's board
            data = market_history.read_past(db, sorted(ids), start, end,
                                            history.session_time(now.date() - timedelta(days=100), time.min),
                                            history.session_time(now.date(), time.min), self.counters)
        else:
            data = read_buckets(db, sorted(ids), start, end)
        self.days = sorted(official_sessions | {d for d, _ in self.delivery} | {d for _, d in data})
        actual_by_month = {(d.year, d.month): d for d in self.expiries}
        for session in self.days:
            for shift in (-1, 0, 1):
                month = date_month(session, shift)
                self.expiries.add(actual_by_month.get(month) or history.monthly_expiry(*month))
        self.rolls.update(d.isoformat() for d in self.days if turnover_window(d, self.expiries))
        self.cycle_start = history.expiry_cycle_start(day, self.expiries)
        self.past_states = {}
        fold_key = None
        if past_fold is not None and compact_history and not overview and not symbols and day == now.date():
            fold_key = (day, tuple((i["symbol"], i["cash"], i["resolved"]) for i in self.items),
                        tuple((sym, tuple(legs)) for sym, legs in sorted(contracts.items())),
                        self.counters.history_through(day - timedelta(days=1)), self.counters.eod,
                        self.counters.delivery, self.counters.instruments,
                        tuple(d for d in self.days if d < day), frozenset(self.expiries),
                        frozenset(self.rolls), self.cycle_start)
            if past_fold.resume(self, fold_key, data, contracts):
                return
        for item in self.items:
            ADMISSION.pause()  # a pause point when this is a background build (admission.py)
            self.fill_stock(item, data, contracts[item["symbol"]], boundary=day if fold_key else None)
        if fold_key is not None:
            past_fold.keep(self, fold_key)

    def fill_stock(self, item, data, contracts, state=None, days=None, boundary=None):
        """Walk the sessions in order, carrying each stock's running values from one session to the next.

        `state` (from an earlier walk that stopped at `self.day`) resumes the walk; `days` limits it;
        with `boundary`, the running values as they stand on reaching that day are kept in
        self.past_states (copied, because the walk goes on changing them). See PastFold."""
        sym = item["symbol"]
        if state is None:
            last_close = last_high = last_low = last_vwap = last_oi = last_keys = None
            ranked_additions = []
            ranked_reductions = []
            prior_ov = []
            self.points[sym] = {}
            volumes = defaultdict(list)
            closes = []
        else:
            (last_close, last_high, last_low, last_vwap, last_oi, last_keys, ranked_additions, ranked_reductions,
             prior_ov, volumes, closes) = copy_state(state)
        kept = boundary is None
        contract = rvol_contract()
        for day in self.days if days is None else days:
            if not kept and day >= boundary:
                self.past_states[sym] = copy_state((last_close, last_high, last_low, last_vwap, last_oi, last_keys,
                                                    ranked_additions, ranked_reductions, prior_ov, volumes, closes))
                kept = True
            stamp = day.isoformat()
            delivery = self.delivery.get((day, sym), {})
            official = self.eod[sym].get(stamp)
            cap = self.slot if day == self.day else None
            show_open_slot = self.include_open_slot and day == self.day
            bars = [b for b in data.get((item["cash"], day), ())
                    if 555 + b.slot * INTERVAL < clock_minutes(history.regular_close(day))
                    and (show_open_slot or slot_end(day, b.slot) <= self.now)]
            if cap is not None:
                bars = [b for b in bars if b.slot <= cap]
                delivery = {}
            if not bars:
                if official and official.get("c") is not None:
                    last_close, last_high, last_low = official["c"], official.get("high"), official.get("low")
                    last_vwap, last_oi = official.get("vwap"), official.get("two_leg_oi")
                    closes.append(last_close)
                elif delivery and not official:
                    self.eod[sym][stamp] = {**delivery, "c": None, "v": None, "oi": None, "doi": None}
                continue
            keys = daily_contracts(day, contracts)
            rolled = bool(last_keys and last_keys != keys)
            if rolled:
                self.rolls.add(stamp)
            leg_bars = [data.get((key, day), ()) for key in keys]
            legs = [{r.slot: r for r in rows} for rows in leg_bars]
            additions = [a for samples in ranked_additions[-19:] for a in samples]
            reductions = [a for samples in ranked_reductions[-19:] for a in samples]
            ov_history = [value for values in prior_ov[-19:] for value in values]
            ov_yard = fmean(ov_history) if ov_history else None
            yard = fmean(additions) if additions else None
            reduction_yard = fmean(reductions) if reductions else None
            self.yardsticks[stamp][sym] = yard
            day_additions, candles, snapshots, points = [], [], {}, []
            day_reductions = []
            day_ov = []
            cumulative = weighted = 0
            complete_so_far = True
            full_metrics = not self.compact_history or day == self.day
            prev_bar = None
            previd = None
            last_slot = expected_slots(day) - 1
            seen = {}  # today's whole buckets so far (slot -> volume), for RVOL after a gap (rvol_recovered)
            for bar in bars:
                start = previd is None
                # RVOL (8 Dec 2026): the newest bucket of a day may be short (the forming candle while the
                # market is open, or a final candle missing its last minutes). Its volume still counts,
                # against the usual volume by the same minute (rvol_reference); only whole buckets join
                # the reference and keep complete_so_far.
                contiguous = bar.slot == (0 if start else previd + 1)
                whole_or_last = bar.minutes == INTERVAL or bar is bars[-1]
                counted = complete_so_far and contiguous and bar.volume is not None and whole_or_last
                # RVOL contract 2 (15 Dec 2026, opt-in): by the minute only while this bucket's slot is still open
                # in the live session; volume, VWAP and every other field keep `counted` whatever the contract
                rvol_whole = whole_or_last if contract == 1 else bar.minutes == INTERVAL or (
                    show_open_slot and bar is bars[-1] and slot_end(day, bar.slot) > self.now)
                rvol_counted = counted and rvol_whole
                complete_so_far &= bar.minutes == INTERVAL and bar.volume is not None and contiguous
                cumulative += bar.volume or 0
                weighted += bar.weighted or 0
                levels = tuple(leg[bar.slot].oi if bar.slot in leg else None for leg in legs)
                total = combined_oi(levels)
                prior = tuple(leg[bar.slot - 1].oi if bar.slot - 1 in leg else None for leg in legs)
                base = combined_oi(prior) if not start else last_oi if not rolled and bar.slot == 0 else None
                delta = total - base if total is not None and base is not None else None
                future_buckets = [leg.get(bar.slot) for leg in legs]
                future_volume = (sum(b.volume for b in future_buckets)
                                 if all(b is not None and b.minutes == INTERVAL and b.volume is not None
                                        for b in future_buckets) else None)
                if delta is not None and delta > 0:
                    day_additions.append(delta)
                    if future_volume and delta <= future_volume:
                        day_ov.append(100 * delta / future_volume)
                if delta is not None and delta < 0:
                    day_reductions.append(-delta)
                if full_metrics:
                    reference = rvol_reference(volumes, bar.slot, min(bar.minutes, INTERVAL), bar.slot == last_slot,
                                               own=contract != 1 and counted)
                    rvol = 100 * cumulative / reference if rvol_counted and reference else None
                    if not rvol_counted and bar.volume is not None and rvol_whole:
                        # the legacy value is blank only because an earlier bucket of today is missing, short or
                        # uncounted: compare the buckets really observed with the same buckets of earlier sessions
                        usual = rvol_recovered(volumes[BUCKETS_KEY], seen, bar.slot, bar.minutes)
                        rvol = 100 * (sum(seen.values()) + bar.volume) / usual if usual else None
                    sessions = ([*closes, bar.close]) if closes else [bar.close]
                    sma20 = fmean(sessions[-20:]) if len(sessions) >= 20 else None
                    sma50 = fmean(sessions[-50:]) if len(sessions) >= 50 else None
                    snapshots[bar.slot] = {
                        "price": bar.close, "change": pct(bar.close, last_close), "volume": cumulative if counted else None,
                        "intervalChange": pct(bar.close, prev_bar.close) if prev_bar else None,
                        "oi": total, "oiPct": pct(total, last_oi) if not rolled else None, "doi": delta,
                        "vwap": weighted / cumulative if cumulative and counted else None,
                        "pdVwap": last_vwap, "rvol": rvol, "sma20": sma20, "sma50": sma50,
                        "open": bar.open, "high": bar.high, "low": bar.low,
                        "dayOpen": bars[0].open if bars[0].slot == 0 else None,
                        "previousClose": last_close, "previousHigh": last_high, "previousLow": last_low,
                        "additionAverage": yard, "reductionAverage": reduction_yard,
                        "provisional": not bar.historical or not complete_so_far
                    }
                    points.append({"c": bar.close, "pv": bar.weighted / bar.volume if bar.weighted is not None and bar.volume else None,
                                   "psrc": "minute_vwap" if bar.weighted is not None and bar.volume else "close",
                                   "a": delta if stamp not in self.rolls else None, "y": yard,
                                   "pc": prev_bar.close if prev_bar else last_close,
                                   "d": stamp, "j": stamp, "k": bar.slot + 1,
                                   "time": int(slot_end(day, bar.slot).timestamp())})
                if full_metrics or day >= self.cycle_start:
                    candles.append({"time": slot_end(day, bar.slot).strftime("%H:%M"), "close": bar.close,
                                    "doi_eff_k": delta / 1000 if delta is not None else None,
                                    "oi_added_eff_pct": 100 * max(0, delta) / yard if delta is not None and yard else None,
                                    "avg_oi_added_k": yard / 1000 if yard else None,
                                    "vwap": weighted / cumulative if complete_so_far and cumulative else None, "pd_close": last_close,
                                    "fut_volume": future_volume, "avg_ov_ratio_pct": ov_yard})
                if complete_so_far:
                    volumes[bar.slot].append(cumulative)
                if bar.minutes == INTERVAL and bar.volume is not None:
                    seen[bar.slot] = bar.volume
                prev_bar, previd = bar, bar.slot
            volumes[BUCKETS_KEY].append(session_buckets(bars))
            self.candles[stamp][sym] = candles
            self.points[sym][stamp] = points
            self.intraday[sym, day] = snapshots
            expected = expected_slots(day)
            cash_closed = cap is None and self.now >= history.session_time(day, history.regular_close(day))
            future_closed = self.now >= history.session_time(day, history.regular_close(day, True))
            if cash_closed and bars[-1].slot == expected - 1:
                if day_additions and stamp not in self.rolls:
                    ranked_additions.append(day_additions)
                if day_reductions and stamp not in self.rolls:
                    ranked_reductions.append(day_reductions)
                if day_ov and stamp not in self.rolls:
                    prior_ov.append(day_ov)
                cash_volume = covered_volume(bars, expected - 1) if complete_so_far else None
                # the whole session's volume, whatever the closing time was that day (RVOL of the last slot)
                day_volume = cash_volume if cash_volume is not None else (official or {}).get("v")
                if day_volume:
                    volumes[CLOSE_KEY].append(day_volume)
                cash_vwap = weighted / cash_volume if cash_volume else None
                recent_futures = tuple(rows[-1].oi if rows and rows[-1].slot ==
                                       (clock_minutes(history.regular_close(day, True)) - 556) // INTERVAL else None
                                       for rows in leg_bars)
                close_oi = combined_oi(recent_futures) if future_closed else None
                change_oi = close_oi - last_oi if close_oi is not None and last_oi is not None and not rolled else None
                day_open = bars[0].open if bars[0].slot == 0 else None
                self.eod[sym][stamp] = official or {**delivery, "c": bars[-1].close, "v": cash_volume, "open": day_open,
                                        "vwap": cash_vwap, "oi": close_oi, "doi": change_oi,
                                        "high": max(b.high for b in bars), "low": min(b.low for b in bars),
                                        "prev_close": last_close}
                final = self.eod[sym][stamp]
                last_close, last_vwap, last_keys = final["c"], final.get("vwap"), keys
                last_oi = final.get("two_leg_oi") if official else close_oi
                closes.append(last_close)
                last_high = final.get("high") if official or complete_so_far else None
                last_low = final.get("low") if official or complete_so_far else None
            elif delivery and not official:
                self.eod[sym][stamp] = {**delivery, "c": None, "v": None, "oi": None, "doi": None}
        if not kept:
            self.past_states[sym] = copy_state((last_close, last_high, last_low, last_vwap, last_oi, last_keys,
                                                ranked_additions, ranked_reductions, prior_ov, volumes, closes))

    def rows_at(self, slot):
        keys = ("price", "change", "volume", "intervalChange", "oi", "oiPct", "doi",
                "vwap", "pdVwap", "rvol", "sma20", "sma50", "provisional")
        rows = []
        for item in self.items:
            sym = item["symbol"]
            snapshot = self.intraday.get((sym, self.day), {}).get(slot)
            past = self.delivery_history[sym][-20:]
            rows.append({**item, **dict.fromkeys(keys), **(snapshot or {}),
                         "delivery": self.delivery.get((self.day, sym), {}).get("dp") if self.slot is None else None,
                         "deliveryAvg": mean(past) if len(past) == 20 else None})
        return rows

    def table(self, include_breadth=True):
        slots = sorted({slot for (_, d), values in self.intraday.items() if d == self.day for slot in values})
        cursor = self.slot if self.slot is not None else max(slots, default=None)
        rows = self.rows_at(cursor)
        stocks = [r for r in rows if not r["benchmark"]]
        previous = self.rows_at(cursor - 1) if cursor is not None else []
        by_sector = defaultdict(list)
        before = defaultdict(list)
        for row in previous:
            if not row["benchmark"] and row["sector"] != UNCLASSIFIED:
                before[row["sector"]].append(row)
        for row in stocks:
            if row["sector"] == UNCLASSIFIED:
                continue
            by_sector[row["sector"]].append(row)
        sectors = []
        for sector, members in sorted(by_sector.items()):
            industry = defaultdict(list)
            for row in members:
                industry[row["industry"]].append(row)
            sectors.append({"name": sector, **group_stat(members, group_stat(before[sector])),
                            "industries": [{"name": name, **group_stat(values)}
                                           for name, values in sorted(industry.items())]})
        return {"day": self.day, "slot": cursor, "slots": slots, "stocks": rows,
                "market": group_stat(stocks, group_stat([r for r in previous if not r["benchmark"]])),
                "sectors": sectors,
                "breadth": [{"slot": key, **group_stat([r for r in self.rows_at(key) if not r["benchmark"]])}
                            for key in slots] if include_breadth else []}

    def scan(self):
        expiry_bound = self.day - timedelta(days=1)
        actual = max((day for day in self.expiries if day <= expiry_bound), default=None)
        start = history.expiry_cycle_start(self.day, self.expiries)
        if actual and actual >= start:
            start = actual + timedelta(days=1)
        expiry = max((d for d in self.expiries if d < start), default=None)
        sessions = [d for d in self.days if d <= self.day]
        dates = [d.isoformat() for d in sessions if d >= start]
        before = [d.isoformat() for d in sessions if d < start and d not in self.expiries][-20:]
        inst = {r["symbol"]: (r["company"], r["sector"], r["industry"]) for r in self.items if not r["benchmark"]}
        stamp = self.day.isoformat()
        live = stamp if any(stamp not in self.eod[s] or self.eod[s][stamp].get("c") is None
                            for s in self.candles.get(stamp, {})) else None
        safe_eod = self.eod
        if self.slot is not None:
            safe_eod = {name: {key: value for key, value in values.items() if key < stamp}
                        for name, values in self.eod.items()}
        return rank_scan(cfg=rules(), day=stamp, dates=dates, expiry=expiry.isoformat() if expiry else None,
                         expiries={d.isoformat() for d in self.expiries}, roll=self.rolls, base=before,
                         eod=safe_eod, latest=self.candles.get(stamp, {}), cand=self.candles,
                         yardsticks=self.yardsticks, instruments=inst, live_day=live)

    def live_steady(self):
        stamp = self.day.isoformat()
        candles = self.candles.get(stamp, {})
        if not candles:
            return None
        cfg = strategy_settings()
        roll = stamp in self.rolls
        rows = []
        for item in self.items:
            symbol = item["symbol"]
            if item["benchmark"] or symbol not in candles:
                continue
            score = steady_buildup(candles[symbol], cfg, roll=roll)
            if score is not None:
                rows.append({"symbol": symbol, "tv_symbol": symbol, **score})
        latest = max(row[-1]["time"] for row in candles.values() if row)
        return {"as_of": stamp, "scan_time": latest, "roll_window": roll, "steady": rows}

    def live_steady_history(self):
        """Reconstruct the existing steady score at each closed candle, using only its prefix."""
        stamp = self.day.isoformat()
        candles = self.candles.get(stamp, {})
        cfg = strategy_settings()
        roll = stamp in self.rolls
        by_time = defaultdict(list)
        fields = ("usable_candles", "provisional", "strong", "score", "added_candles",
                  "ov_vs_usual", "net_units", "side", "price_ok")
        for item in self.items:
            symbol = item["symbol"]
            if item["benchmark"]:
                continue
            series = sorted(candles.get(symbol, ()), key=lambda c: c["time"])
            for i, candle in enumerate(series):
                rows = by_time[candle["time"]]
                score = steady_buildup(series[:i + 1], cfg, roll=roll)
                if score is not None:
                    rows.append({"symbol": symbol, **{k: score[k] for k in fields}})
        return [{"as_of": stamp, "scan_time": capture, "roll_window": roll, "steady": rows}
                for capture, rows in sorted(by_time.items())]

    def stock_detail(self, symbol):
        stamp = self.day.isoformat()
        day_map = self.points.get(symbol, {})
        sessions = sorted(d for d in day_map if d < stamp)[-3:]
        seq = [p for d in [*sessions, stamp] for p in day_map.get(d, [])]
        summary = self.eod.get(symbol, {})
        history_rows = [{"day": d, **v} for d, v in sorted(summary.items()) if d <= stamp][-50:]
        mid = None
        yard = self.yardsticks.get(stamp, {}).get(symbol)
        if yard:
            seq = [{**point, "y": yard} for point in seq]
        if seq:
            settings = oic_settings(rules())
            daily_ranges = []
            for session, daily in sorted(summary.items()):
                if session >= stamp or daily.get("high") is None or daily.get("low") is None:
                    continue
                high, low, previous = daily["high"], daily["low"], daily.get("prev_close")
                size = high - low
                if previous is not None:
                    size = max(size, abs(high - previous), abs(low - previous))
                daily_ranges.append(size)
            spread = mean(daily_ranges[-14:]) if len(daily_ranges) >= 5 else None
            result = walk(seq, spread, settings)
            mid = {"price": result["oic"], "points": result["pts"],
                   "steps": [{"time": p["time"], "price": v} for p, v in zip(seq, result["line"]) if v is not None],
                   "zones": zones_of(result["pts"], spread, settings, seq[-1]["c"])}
        slots = self.intraday.get((symbol, self.day), {})
        cursor = self.slot if self.slot is not None else max(slots, default=None)
        row = next((r for r in self.rows_at(cursor) if r["symbol"] == symbol), None)
        return {"day": self.day, "stock": row, "daily": history_rows, "oic": mid}
