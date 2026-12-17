"""Kite minute history for dated futures and their NSE cash dependencies."""
import calendar
import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
from time import monotonic, perf_counter

import requests

from market_pulse import market_calendar
from market_pulse.admission import ADMISSION
from market_pulse.focus import FOCUS
from market_pulse.perf import RECORDER
from market_pulse.revisions import REVISIONS

from . import collector

IST = collector.IST
OPEN, CLOSE = time(9, 15), time(15, 30)
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
SOURCE = "kite_historical"
# THE SOURCE RULE: which stored row is "the" one-minute candle when both sources hold the same minute.
# Every reader of prices, volume or OI from market.bars_1m applies it (bar_store.BARS_SQL,
# market_view.BUCKET_SQL, server.candles, the market.candles_1m view; tests/test_phase2.py checks this).
#   1. Kite minute history ('kite_historical') wins over the live WebSocket minute ('kite_websocket').
#      History is Kite's own finished candle; the WebSocket minute is built here from ticks and stays
#      provisional until history replaces it (usually within one backfill pass, about 6 minutes).
#   2. Within one source, the row observed last wins (last_observed_at, newest first).
#   3. The rows themselves are never changed or deleted: both sources stay stored, so the choice can be
#      audited (/api/continuity) and changed later. Missing values (volume, OI) are never filled from the
#      other source: the chosen row is used as it is.
PREFERRED_CANDLES = """QUALIFY row_number() OVER (PARTITION BY instrument_id, bar_start ORDER BY
    CASE source WHEN 'kite_historical' THEN 0 WHEN 'kite_websocket' THEN 1 ELSE 2 END,
    last_observed_at DESC NULLS LAST) = 1"""
FUTURE = re.compile(r"(.+)(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)FUT")
HOLIDAYS = market_calendar.HOLIDAYS


class HistoryError(Exception):
    pass


class AuthenticationError(HistoryError):
    pass


class Stopping(Exception):
    pass


def regular_day(day):
    return day.weekday() < 5 and day not in HOLIDAYS


def session_time(day, clock):
    return datetime.combine(day, clock, IST)


def regular_close(day, futures=False, index_expiry=False):
    return market_calendar.closing_time(day, futures, index_expiry)


def monthly_expiry(year, month):
    day = date(year, month, calendar.monthrange(year, month)[1])
    while day.weekday() != 1:
        day -= DAY
    while not regular_day(day):
        day -= DAY
    return day


def expiry_cycle_start(day, expiries=(), *, earlier_cycles=0):
    """First regular session after the monthly roll for the requested cycle."""
    known = {(expiry.year, expiry.month): expiry for expiry in expiries}

    def expiry_of(month):
        return known.get((month.year, month.month)) or monthly_expiry(month.year, month.month)

    month = day.replace(day=1)
    if day <= expiry_of(month):
        month = (month - DAY).replace(day=1)
    for _ in range(earlier_cycles):
        month = (month - DAY).replace(day=1)
    opening = expiry_of(month) + DAY
    while not regular_day(opening):
        opening += DAY
    return opening


def lifecycle(expiry):
    """Nominal first regular session, for the gap audit. An earlier date is queried."""
    year, month = divmod(expiry.year * 12 + expiry.month - 1 - 3, 12)
    month += 1
    previous = monthly_expiry(year, month)
    first = previous + DAY
    while not regular_day(first):
        first += DAY
    return first


def resolve(session, today, only=()):
    """Resolve dated futures by trading symbol. Kite's NFO name may be empty."""
    def master(exchange):
        response = collector.login.request(session, "GET", "/instruments/" + exchange)
        return csv.DictReader(response.text.splitlines())

    universe = json.loads((collector.ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))
    cash = {}
    for row in master("NSE"):
        cash[row["tradingsymbol"]] = row
    index_roots = set(universe["index_futures"])
    legs, unmapped = {}, []
    for row in master("NFO"):
        if row["instrument_type"] != "FUT" or not row["expiry"] or row["expiry"] < today.isoformat():
            continue
        match = FUTURE.fullmatch(row["tradingsymbol"])
        if not match:
            unmapped.append("unrecognised future " + row["tradingsymbol"])
            continue
        symbol = match[1]
        if only and symbol not in only:
            continue
        if symbol not in index_roots:
            cash_row = cash.get(symbol)
            if cash_row is None:
                unmapped.append("no NSE mapping for " + row["tradingsymbol"])
                continue
            if cash_row["instrument_type"] != "EQ" or cash_row["segment"] == "INDICES":
                continue
        legs.setdefault(symbol, []).append(row)
    required = set(only) if only else index_roots | set(universe["stocks"])
    unmapped.extend("no current future for " + symbol for symbol in sorted(required - legs.keys()))
    selected, jobs, mapping = {}, {}, []
    for symbol in sorted(legs, key=lambda key: (key not in ("NIFTY", "BANKNIFTY", "SBIN"), key)):
        contracts = sorted(legs[symbol], key=lambda row: row["expiry"])
        expiries = [date.fromisoformat(row["expiry"]) for row in contracts]
        cash_start = min(today - 100 * DAY, expiry_cycle_start(today, expiries, earlier_cycles=1))
        if len(contracts) < 2:
            unmapped.append(f"next-month future unavailable for {symbol}")
        if symbol in index_roots:
            cash_row = cash.get({"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"}[symbol])
        else:
            cash_row = cash[symbol]
        for row in [*contracts, *([cash_row] if cash_row else [])]:
            token = int(row["instrument_token"])
            identity = f'{row["exchange"]}:{row["tradingsymbol"]}'
            selected[token] = row
            mapping.append((identity, symbol, today))
            if row["instrument_type"] == "FUT":
                expiry = date.fromisoformat(row["expiry"])
                jobs[token] = identity, expiry - 115 * DAY, lifecycle(expiry), True, (expiry if symbol in index_roots else None)
            else:
                jobs[token] = identity, cash_start, cash_start, False, None
    if not only:
        for symbol in universe["indices"]:
            if row := cash.get(symbol):
                selected[int(row["instrument_token"])] = row
            else:
                unmapped.append("no NSE index mapping for " + symbol)
    if not legs or len(selected) > 3000:
        raise HistoryError("Kite master produced no eligible futures or too many live subscriptions.")
    return selected, jobs, mapping, unmapped


def parse_candles(raw, start, end, futures):
    if not isinstance(raw, list):
        raise HistoryError("Kite candle list missing.")
    parsed = {}
    for row in raw:
        if not isinstance(row, list) or len(row) not in (6, 7):
            raise HistoryError("Unexpected Kite candle shape.")
        try:
            stamp = datetime.fromisoformat(row[0])
            if stamp.utcoffset() is None or stamp.second or stamp.microsecond:
                raise ValueError
            stamp = stamp.astimezone(IST)
            if not start <= stamp < end:
                raise ValueError
            o, h, lo, c = (Decimal(str(value)) for value in row[1:5])
            if not all(v.is_finite() and v > 0 for v in (o, h, lo, c)):
                raise ValueError
            if not lo <= min(o, c) <= max(o, c) <= h:
                raise ValueError
            volume = row[5]
            oi = row[6] if futures and len(row) == 7 else None
            if type(volume) is not int or volume < 0:
                raise ValueError
            if oi is not None and (type(oi) is not int or oi < 0):
                raise ValueError
        except (ValueError, TypeError, InvalidOperation):
            raise HistoryError("Invalid timestamp, price, volume or OI in a Kite candle.") from None
        candle = (stamp, o, h, lo, c, volume, oi)
        if stamp in parsed and parsed[stamp] != candle:
            raise HistoryError("Conflicting Kite candles at the same minute.")
        parsed[stamp] = candle
    return parsed


class HistoryClient:
    def __init__(self, session, stop):
        self.session = session
        self.stop = stop
        self.next_request = 0.0

    def wait(self, seconds):
        if self.stop.wait(max(0, seconds)):
            raise Stopping

    def get(self, token, start, end, futures):
        path = f"/instruments/historical/{token}/minute"
        params = {"from": start.strftime("%Y-%m-%d %H:%M:%S"),
                  "to": (end - MINUTE).strftime("%Y-%m-%d %H:%M:%S"),
                  "continuous": 0, "oi": int(futures)}
        for attempt in range(5):
            self.wait(self.next_request - monotonic())
            self.next_request = monotonic() + 0.4
            delay = min(30, 2 ** attempt)
            try:
                response = self.session.get(collector.login.API + path, params=params,
                                            timeout=(8, 25), allow_redirects=False)
                status = response.status_code
                if status in (401, 403):
                    raise AuthenticationError("Kite rejected the historical-data session or permissions.")
                if status == 200:
                    data = response.json()
                    if isinstance(data, dict) and data.get("status") == "success":
                        return parse_candles((data.get("data") or {}).get("candles"), start, end, futures)
                    error = "Kite returned an invalid historical response."
                elif status == 429 or 500 <= status <= 599:
                    error = f"Kite history HTTP {status} after retries."
                    if status == 429:
                        delay = max(delay, 10)
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = max(delay, int(retry_after))
                else:
                    raise HistoryError(f"Kite history HTTP {status}.")
            except (requests.RequestException, ValueError, AttributeError) as exc:
                error = "Kite historical request failed (" + type(exc).__name__ + ")."
            except HistoryError as exc:
                if isinstance(exc, AuthenticationError) or str(exc).startswith("Kite history HTTP"):
                    raise
                error = str(exc)
            if attempt < 4:
                self.wait(delay)
        raise HistoryError(error)


def init_tables(db, mapping):
    db.execute("""CREATE TABLE IF NOT EXISTS market.instrument_underlying (
        instrument_id VARCHAR PRIMARY KEY, underlying VARCHAR NOT NULL, mapped_on DATE NOT NULL)""")
    if mapping:
        db.executemany("INSERT OR REPLACE INTO market.instrument_underlying VALUES (?,?,?)", mapping)
        REVISIONS.saved_instruments()
    db.execute("""CREATE TABLE IF NOT EXISTS market.history_requests (
        instrument_id VARCHAR, range_start TIMESTAMPTZ, range_end TIMESTAMPTZ,
        fetched_at TIMESTAMPTZ, row_count INTEGER, missing_minutes INTEGER,
        missing_oi INTEGER, first_candle TIMESTAMPTZ, last_candle TIMESTAMPTZ,
        error VARCHAR, PRIMARY KEY (instrument_id, range_start, range_end))""")
    db.execute("""CREATE TABLE IF NOT EXISTS market.history_gaps (
        instrument_id VARCHAR, range_start TIMESTAMPTZ, range_end TIMESTAMPTZ,
        gap_start TIMESTAMPTZ, gap_end TIMESTAMPTZ, reason VARCHAR,
        PRIMARY KEY (instrument_id, range_start, range_end, gap_start, reason))""")
    # Current state per instrument (one row each); the full request history stays in history_requests.
    db.execute("""CREATE TABLE IF NOT EXISTS market.history_state (
        instrument_id VARCHAR PRIMARY KEY, covered_through TIMESTAMPTZ, last_request_at TIMESTAMPTZ,
        last_rows INTEGER, last_missing INTEGER, last_error VARCHAR)""")
    db.execute(f"""CREATE OR REPLACE VIEW market.candles_1m AS
        SELECT * FROM market.bars_1m {PREFERRED_CANDLES}""")


def get_gaps(candles, start, end, eligible, futures, index_expiry=None):
    gaps = []
    day = max(start.date(), eligible)
    while day <= end.date():
        if regular_day(day):
            minute = max(start, session_time(day, OPEN))
            limit = min(end, session_time(day, regular_close(day, futures, day == index_expiry)))
            run, reason = None, None
            while minute < limit:
                candle = candles.get(minute)
                current = ("no_candle" if candle is None else
                           "no_oi" if futures and candle[-1] is None else None)
                if current != reason:
                    if run is not None:
                        gaps.append((run, minute, reason))
                    run, reason = (minute if current else None), current
                minute += MINUTE
            if run is not None:
                gaps.append((run, limit, reason))
        day += DAY
    return gaps


def store(db, identity, start, end, candles, gaps, futures, error=None):
    """Save one fetched window in its own transaction."""
    store_many(db, [(identity, start, end, candles, gaps, futures, error)])


def store_many(db, items):
    """Save several fetched windows (identity, start, end, candles, gaps, futures, error) in one
    transaction: all of them, or none."""
    changes = []
    db.execute("BEGIN")
    try:
        for item in items:
            changes.append((item[0], _store_rows(db, *item)))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    for identity, changed in changes:
        REVISIONS.saved_history(identity, changed)  # after the commit (revisions.py)


def _store_rows(db, identity, start, end, candles, gaps, futures, error=None):
    now = datetime.now(IST)
    null_oi = sum(futures and row[-1] is None for row in candles.values())
    missing = sum(int((b - a) // MINUTE) for a, b, kind in gaps if kind == "no_candle")
    changed = []
    if candles:
        columns = [list(column) for column in zip(*candles.values())]
        # RETURNING lists only rows really inserted or changed (an identical row is skipped by the
        # WHERE below), so the change counters move only when the data did.
        changed = db.execute("""
            INSERT INTO market.bars_1m
            SELECT ?, ts, o, h, l, c, v, oi, NULL, 'kite_historical',
                   CASE WHEN ? AND oi IS NULL THEN 'missing_oi' ELSE 'api' END, true, ?
            FROM (SELECT unnest(?::TIMESTAMPTZ[]) ts, unnest(?::DECIMAL(18,6)[]) o,
                unnest(?::DECIMAL(18,6)[]) h, unnest(?::DECIMAL(18,6)[]) l,
                unnest(?::DECIMAL(18,6)[]) c, unnest(?::BIGINT[]) v, unnest(?::BIGINT[]) oi)
            ON CONFLICT (instrument_id, bar_start, source) DO UPDATE SET
              open=excluded.open, high=excluded.high, low=excluded.low,
              close=excluded.close, volume=excluded.volume, open_interest=excluded.open_interest,
              quality=excluded.quality, last_observed_at=excluded.last_observed_at
            WHERE (market.bars_1m.open, market.bars_1m.high, market.bars_1m.low,
                   market.bars_1m.close, market.bars_1m.volume, market.bars_1m.open_interest)
                  IS DISTINCT FROM (excluded.open, excluded.high, excluded.low,
                                    excluded.close, excluded.volume, excluded.open_interest)
            RETURNING bar_start
        """, [identity, futures, now, *columns]).fetchall()
    db.execute("""DELETE FROM market.history_gaps
                  WHERE instrument_id=? AND range_start=? AND range_end=?""", [identity, start, end])
    if gaps:
        db.execute("""INSERT INTO market.history_gaps
            SELECT ?, ?, ?, unnest(?::TIMESTAMPTZ[]), unnest(?::TIMESTAMPTZ[]), unnest(?::VARCHAR[])
        """, [identity, start, end, *map(list, zip(*gaps))])
    db.execute("INSERT OR REPLACE INTO market.history_requests VALUES (?,?,?,?,?,?,?,?,?,?)",
               [identity, start, end, now, len(candles), missing, null_oi,
                min(candles, default=None), max(candles, default=None), error])
    db.execute("""INSERT INTO market.history_state AS s VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (instrument_id) DO UPDATE SET
          covered_through = CASE WHEN excluded.last_error IS NULL
              THEN greatest(coalesce(s.covered_through, excluded.covered_through), excluded.covered_through)
              ELSE s.covered_through END,
          last_request_at = excluded.last_request_at, last_rows = excluded.last_rows,
          last_missing = excluded.last_missing, last_error = excluded.last_error""",
               [identity, end if error is None else None, now, len(candles), missing, error])
    return [row[0] for row in changed]


def windows(start_day, cutoff, covered, overlap=True):
    current = session_time(start_day, time.min)
    for start, end in sorted(covered):
        if start >= cutoff:
            break
        while current < min(start, cutoff):
            following = min(current + 45 * DAY, start, cutoff)
            yield current, following
            current = following
        current = max(current, end)
    while current < cutoff:
        following = min(current + 45 * DAY, cutoff)
        # A small overlap catches delayed revisions in the previously fetched live tail.
        back = 5 * MINUTE if overlap and following == cutoff and covered else timedelta()
        yield max(session_time(start_day, time.min), current - back), following
        current = following


def merge(spans):
    """Sorted, merged copy of (start, end) spans that touch or overlap."""
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


class Coverage:
    """Which time ranges each instrument already has from Kite, read from the ledger once per process and
    then kept up to date in memory (the ledger used to be read in full before every pass)."""

    def __init__(self, db):
        spans = {}
        for identity, start, end in db.execute("""
            SELECT instrument_id, range_start, range_end FROM market.history_requests WHERE error IS NULL
        """).fetchall():
            spans.setdefault(identity, []).append((start.astimezone(IST), end.astimezone(IST)))
        self.spans = {identity: merge(items) for identity, items in spans.items()}

    def get(self, identity, default=()):
        return self.spans.get(identity, default)

    def add(self, identity, start, end):
        self.spans[identity] = merge([*self.spans.get(identity, ()), (start, end)])


# Order of work in a pass (latency plan Phase 5): instruments with a known gap first (a hole older than
# GAP_AGE, e.g. after a late start or a failed request), then instruments a person is looking at on the
# chart (focus.py, checked again before every request), then the routine check of the newest minutes.
GAP_AGE = timedelta(minutes=30)
# Routine windows are saved several instruments per transaction (fewer commits competing with the
# collector), but never held longer than BATCH_SECONDS. Gap and on-screen windows are saved at once.
BATCH_SIZE, BATCH_SECONDS = 8, 4.0
# Market hours (market_calendar.heavy_work_paused, 17 Dec 2026): today's minutes stay live WebSocket minutes
# until the full check after heavy_work_until. A pass reads only instruments with a hole (holes()) and the
# instruments on screen (with their 5-minute overlap); no earlier days, no 45-day windows, no routine re-check.
# Saves of at most BUSY_ROWS rows, BUSY_PAUSE seconds apart, at the lowest admission priority ("trickle").
BUSY_ROWS, BUSY_PAUSE = 5000, 1.0

# One grouped read per pass: per instrument, the distinct minutes stored (either source) inside its ranges.
HOLES_SQL = """
    WITH r AS (SELECT unnest(?::VARCHAR[]) AS id, unnest(?::TIMESTAMPTZ[]) AS lo, unnest(?::TIMESTAMPTZ[]) AS hi,
                      unnest(?::BIGINT[]) AS expected)
    SELECT r.id, r.lo, r.expected, count(DISTINCT b.bar_start) AS stored
    FROM r LEFT JOIN market.bars_1m b ON b.instrument_id = r.id AND b.bar_start >= r.lo AND b.bar_start < r.hi
    GROUP BY r.id, r.lo, r.expected"""


def holes(db, jobs, spans_by_token, cutoff, today):
    """Identities with at least one hole: a regular-session minute of today inside an uncovered window, older
    than GAP_AGE, with no stored row from either source. One grouped query for every instrument."""
    ids, los, his, expected = [], [], [], []
    for token, spans in spans_by_token:
        identity, _start, eligible, futures, index_expiry = jobs[token]
        if eligible > today:
            continue
        opening = session_time(today, OPEN)
        closing = session_time(today, regular_close(today, futures, today == index_expiry))
        for start, end in spans:
            lo, hi = max(start, opening), min(end, cutoff - GAP_AGE, closing)
            if hi > lo:
                ids.append(identity), los.append(lo), his.append(hi), expected.append((hi - lo) // MINUTE)
    if not ids:
        return set()
    rows = db.execute(HOLES_SQL, [ids, los, his, expected]).fetchall()
    return {identity for identity, _lo, wanted, stored in rows if stored < wanted}


def plan_pass(jobs, cutoff, covered, today=None, on_screen=(), find_holes=None):
    """(gap jobs, routine jobs) as lists of (token, windows); instruments already up to date are left out.
    `today` (market hours): windows start no earlier than that day; only instruments `on_screen` (which re-read
    the overlap of minutes already covered) and those `find_holes(candidates)` names are kept."""
    gaps, routine, candidates = [], [], []
    for token, (identity, start_day, *_rest) in jobs.items():
        if today is not None:
            spans = list(windows(max(start_day, today), cutoff, covered.get(identity, ()),
                                 overlap=identity in on_screen))
        else:
            spans = list(windows(start_day, cutoff, covered.get(identity, ())))
        if spans:
            candidates.append((token, spans))
    if today is not None:
        holed = find_holes(candidates) if find_holes else set()
        candidates = [(token, spans) for token, spans in candidates
                      if jobs[token][0] in on_screen or jobs[token][0] in holed]
    for token, spans in candidates:
        (gaps if len(spans) > 1 or spans[0][0] < cutoff - GAP_AGE else routine).append((token, spans))
    return gaps, routine


def backfill(db, client, jobs, cutoff, covered=None, focus=FOCUS.recent, now=None):
    """One pass. `covered` (a Coverage) is kept between passes by the caller; without it the ledger is read.
    In market hours (`now`, default the clock) the pass is limited to today (see BUSY_ROWS)."""
    covered = covered if covered is not None else Coverage(db)
    now = now or datetime.now(IST)
    busy = now.date() if market_calendar.heavy_work_paused(now) else None
    with ADMISSION.background("history", mark=False):
        return _backfill(db, client, jobs, cutoff, covered, perf_counter(), focus, busy)


def _ordered(jobs, cutoff, covered, focus, counts, busy=None, db=None):
    """Yield (token, windows, urgent) in priority order; the on-screen list is re-read before each job."""
    find = (lambda candidates: holes(db, jobs, candidates, cutoff, busy)) if busy and db is not None else None
    gaps, routine = plan_pass(jobs, cutoff, covered, today=busy, on_screen=set(focus()) if busy else (),
                              find_holes=find)
    counts["gap"], counts["routine"] = len(gaps), len(routine)
    for token, spans in gaps:
        yield token, spans, True
    waiting = dict(routine)
    order = list(waiting)
    by_identity = {jobs[token][0]: token for token in waiting}
    while waiting:
        token = next((by_identity[key] for key in focus() if by_identity.get(key) in waiting), None)
        urgent = token is not None
        if token is None:
            token = next(t for t in order if t in waiting)
        counts["focus"] += urgent
        yield token, waiting.pop(token), urgent


def _backfill(db, client, jobs, cutoff, covered, began, focus=lambda: (), busy=None):
    failed = stored = writes = 0
    write_time = slowest = 0.0
    counts = {"gap": 0, "routine": 0, "focus": 0}
    pending, pending_since = [], 0.0
    kind = "trickle" if busy else "history"

    def save(items):
        nonlocal write_time, slowest, writes
        writing = perf_counter()
        with ADMISSION.working(kind):
            store_many(db, items)
        spent = perf_counter() - writing
        write_time, slowest, writes = write_time + spent, max(slowest, spent), writes + 1
        if spent >= 0.25:
            RECORDER.record("history", "slow_store", spent, instrument=items[0][0], rows=sum(len(i[3]) for i in items),
                            windows=len(items))
        for identity, start, end, *_rest, error in items:
            if error is None:
                covered.add(identity, start, end)
        if busy and not client.stop.is_set():
            client.stop.wait(BUSY_PAUSE)  # market hours: a pause between saves (ends at once when stopping)

    def flush():
        nonlocal pending
        if pending:
            items, pending = pending, []
            save(items)

    try:
        if busy:
            ADMISSION.pause(kind)  # the hole read waits behind everything too
        for token, spans, urgent in _ordered(jobs, cutoff, covered, focus, counts, busy, db):
            identity, start_day, eligible, futures, index_expiry = jobs[token]
            if urgent:
                flush()
            for start, end in spans:
                if client.stop.is_set():
                    raise Stopping
                # Lower priority than the collector, the user's requests and dashboard builds (admission.py);
                # in market hours below everything.
                ADMISSION.pause(kind)
                try:
                    candles = client.get(token, start, end, futures)
                    gaps = get_gaps(candles, start, end, eligible, futures, index_expiry)
                    repair_error = None
                    if gaps:
                        # Re-query a bounded missing span once. Beyond this pass, retain the gaps
                        # for inspection since sparse futures can legitimately have no trades.
                        repair_start, repair_end = gaps[0][0], gaps[-1][1]
                        try:
                            candles.update(client.get(token, repair_start, repair_end, futures))
                            gaps = get_gaps(candles, start, end, eligible, futures, index_expiry)
                        except AuthenticationError:
                            flush()
                            store(db, identity, start, end, candles, gaps, futures, "Reauth needed for gap repair.")
                            raise
                        except HistoryError as exc:
                            repair_error = str(exc)
                            failed += 1
                    item = (identity, start, end, candles, gaps, futures, repair_error)
                    if busy and pending and sum(len(i[3]) for i in pending) + len(candles) > BUSY_ROWS:
                        flush()  # market hours: no save over BUSY_ROWS rows
                    if urgent:
                        save([item])
                    else:
                        if not pending:
                            pending_since = perf_counter()
                        pending.append(item)
                        if len(pending) >= BATCH_SIZE or perf_counter() - pending_since >= BATCH_SECONDS:
                            flush()
                    stored += len(candles)
                except AuthenticationError:
                    raise
                except HistoryError as exc:
                    failed += 1
                    db.execute("INSERT OR REPLACE INTO market.history_requests VALUES (?,?,?,?,?,?,?,?,?,?)",
                               [identity, start, end, datetime.now(IST), None, None, None, None, None, str(exc)])
        flush()
    finally:
        # Windows already fetched are saved even when the pass stops early (stop or sign-in error).
        if pending:
            try:
                flush()
            except Exception:
                pass
    # One line per pass: how long it took, how much was database writing, and the work by priority.
    RECORDER.record("history", "pass", perf_counter() - began, {"write": write_time},
                    instruments=len(jobs), writes=writes, rows=stored, failed=failed,
                    slowest_write_ms=round(slowest * 1000, 1), market_hours=busy is not None, **counts)
    return stored, failed
