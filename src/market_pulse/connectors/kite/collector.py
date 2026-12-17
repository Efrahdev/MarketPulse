"""Persistent local Kite collector. Run with Python 3.14 and leave the console open."""
import argparse
import csv
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import struct
import sys
from threading import Condition, Lock, Thread
import time
from urllib.parse import urlencode

import duckdb
import requests
from websockets.sync.client import connect

from contextlib import nullcontext

try:
    from market_pulse.admission import ADMISSION
    from market_pulse.live_minutes import LIVE
    from market_pulse.perf import RECORDER
    from market_pulse.revisions import REVISIONS
except ImportError:  # run as a stand-alone script without the package on the path
    ADMISSION = LIVE = RECORDER = REVISIONS = None

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("kite_login", Path(__file__).with_name("live_check.py"))
login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(login)
IST = login.IST
STATUS = ROOT / "runtime" / "collector_status.json"
# Seconds after a minute ends before it is saved, so its late ticks (accepted up to 120 s old) still land in it
# before the one insert. A tick later than that updates the saved row as before.
SAVE_GRACE = 2
DB = ROOT / "data" / "database" / "market_pulse.duckdb"


def status(stage, **details):
    """Write the status file. Never raises: on Windows the rename fails while another process (the Control Centre,
    antivirus, indexing) has the file open, and a status file must not stop the collector (8 Dec 2026). Retries
    3 times 50 ms apart, then skips this write; the next one comes 10 s later."""
    payload = {"stage": stage, "updated_ist": datetime.now(IST).isoformat(timespec="seconds"), **details}
    temporary = STATUS.with_suffix(".tmp")
    for attempt in range(3):
        try:
            STATUS.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            temporary.replace(STATUS)
            return
        except OSError as exc:  # PermissionError is an OSError
            if attempt == 2:
                print(f"Collector status file not written this time ({type(exc).__name__}: {exc}); "
                      "the next write is in 10 s.", file=sys.stderr, flush=True)
                return
            time.sleep(0.05)

def instruments(session):
    universe = json.loads((ROOT / "config" / "universe.json").read_text(encoding="utf-8-sig"))
    cash = list(csv.DictReader(login.request(session, "GET", "/instruments/NSE").text.splitlines()))
    futures = list(csv.DictReader(login.request(session, "GET", "/instruments/NFO").text.splitlines()))
    cash_map = {r["tradingsymbol"]: r for r in cash}
    today = datetime.now(IST).date().isoformat()
    legs = {}
    for row in futures:
        if row["instrument_type"] == "FUT" and row["expiry"] >= today:
            legs.setdefault(row["name"], []).append(row)
    selected, missing = {}, []
    for symbol in universe["stocks"]:
        row = cash_map.get(symbol)
        if row and row["instrument_type"] == "EQ":
            selected[int(row["instrument_token"])] = row
        else:
            missing.append("cash " + symbol)
        contracts = sorted(legs.get(symbol, []), key=lambda r: r["expiry"])[:2]
        if len(contracts) != 2:
            missing.append("futures " + symbol)
        for row in contracts:
            selected[int(row["instrument_token"])] = row
    for symbol in universe["indices"]:
        row = cash_map.get(symbol)
        if row:
            selected[int(row["instrument_token"])] = row
        else:
            missing.append("index " + symbol)
    for symbol in universe["index_futures"]:
        for row in sorted(legs.get(symbol, []), key=lambda r: r["expiry"])[:2]:
            selected[int(row["instrument_token"])] = row
    if not selected or len(selected) > 3000:
        raise login.CheckError("Instrument count is outside this collector's supported range.")
    return selected, missing

def decode(frame):
    if len(frame) <= 1:
        return
    count = struct.unpack_from(">H", frame)[0]
    offset = 2
    for _ in range(count):
        if offset + 2 > len(frame):
            raise ValueError("Short packet header")
        size = struct.unpack_from(">H", frame, offset)[0]
        start = offset + 2
        offset = start + size
        if offset > len(frame):
            raise ValueError("Short quote packet")
        if size == 184:
            values = struct.unpack_from(">16I", frame, start)
            yield {"token": values[0], "price": values[1] / 100, "trade_quantity": values[2], "volume": values[4],
                   "oi": values[12], "timestamp": values[15], "trade_time": values[11],
                   "previous_close": values[10] / 100}
        elif size == 32:
            values = struct.unpack_from(">8I", frame, start)
            yield {"token": values[0], "price": values[1] / 100, "volume": None,
                   "oi": None, "timestamp": values[7], "trade_time": values[7],
                   "previous_close": values[5] / 100}

class MinuteBuilder:
    def __init__(self, selected):
        self.selected = selected
        self.previous = {}
        self.bars = {}
        self.dirty = set()
        self.open = set()  # bars not yet saved as closed
        self.trade_stream_from = None
        self.last_trade = {}
        self.heaviest = {}
        self.dirty_trades = set()
        self.received = set()
        self.last_tick = {}  # token -> exchange time of its newest accepted tick (Control Centre data health)
        self.last_exchange = 0
        self.updates = 0
        self.gap = False
        # The chart reads unsaved minutes from another thread (live_minutes.py): every change to the bars
        # and the sets below happens under this lock. Only the WebSocket thread changes them.
        self.lock = Lock()
        self.touched = {}  # token -> count of changes to its unsaved minutes
        self.flight = set()  # minutes handed to the writer and not yet confirmed saved
        self.flight_trades = set()

    def tick_ages(self, now=None):
        """(instrument id, seconds since its newest accepted tick, or None if none yet) per subscription."""
        now = time.time() if now is None else now
        with self.lock:
            last = dict(self.last_tick)
        return [(row["exchange"] + ":" + row["tradingsymbol"], now - last[token] if token in last else None)
                for token, row in self.selected.items()]

    def cash_quotes(self, tokens):
        """Read already accepted quotes; no extra Kite request."""
        with self.lock:
            return {identity: {"price": q["price"], "previous_close": q.get("previous_close") or None,
                               "as_of": q["timestamp"]}
                    for token, identity in tokens.items()
                    if (q := self.previous.get(token)) and q["price"] > 0}

    def touch_count(self, tokens):
        with self.lock:
            return sum(self.touched.get(token, 0) for token in tokens)

    def unsaved(self, tokens):
        """(token, minute, bar copy, closed) for minutes of these tokens that may differ from disk."""
        now = time.time()
        with self.lock:
            keys = [key for key in self.open | self.dirty | self.flight if key[0] in tokens]
            return [(token, minute, dict(self.bars[token, minute]), minute + 60 <= now) for token, minute in keys]

    def unsaved_trades(self, tokens):
        with self.lock:
            return [(token, (minute, *self._trade(token, minute))) for token, minute in self.dirty_trades | self.flight_trades
                    if token in tokens]

    def _trade(self, token, minute):
        quantity, stamp, volume, price = self.heaviest[token, minute]
        return stamp, price, quantity, volume

    def disconnected(self):
        with self.lock:
            self._disconnected()

    def _disconnected(self):
        self.previous.clear()
        self.trade_stream_from = None
        for key in self.open:
            bar = self.bars[key]
            if key[1] + 60 > time.time():
                bar['quality'] = 'connection_gap'
                bar['volume'] = None
                self.dirty.add(key)
                self.touched[key[0]] = self.touched.get(key[0], 0) + 1

    def accept_trade(self, token, quote):
        quantity = quote.get("trade_quantity")
        volume, stamp = quote["volume"], quote["trade_time"]
        if (self.trade_stream_from is None or not quantity or not volume or quote["price"] <= 0
                or not self.trade_stream_from <= stamp <= quote["timestamp"]):
            return
        day = datetime.fromtimestamp(stamp, IST).date()
        previous = self.last_trade.get(token)
        if previous and (stamp < previous[2] or day == previous[0] and volume <= previous[1]):
            return
        self.last_trade[token] = day, volume, stamp

        key = token, stamp // 60 * 60
        old = self.heaviest.get(key)
        if old is None or trade_rank(quantity, stamp, volume) > trade_rank(*old[:3]):
            self.heaviest[key] = quantity, stamp, volume, quote["price"]
            self.dirty_trades.add(key)
            self.touched[token] = self.touched.get(token, 0) + 1

    def accept(self, quote, now):
        with self.lock:
            self._accept(quote, now)

    def _accept(self, quote, now):
        token = quote["token"]
        stamp = quote["timestamp"]
        if token not in self.selected or not stamp or not -5 <= now - stamp <= 120:
            return
        old = self.previous.get(token)
        if old and stamp < old["timestamp"]:
            return
        self.accept_trade(token, quote)
        minute = stamp // 60 * 60
        self.received.add(token)
        self.last_tick[token] = stamp
        self.last_exchange = max(self.last_exchange, stamp)
        self.updates += 1
        row = self.selected[token]
        key = (token, minute)
        bar = self.bars.get(key)
        traded = quote["trade_time"] >= minute and quote["price"] > 0
        if bar is None and traded:
            partial = old is None or old["timestamp"] < minute - 60
            bar = {"open": quote["price"], "high": quote["price"], "low": quote["price"],
                   "close": quote["price"], "volume": None if partial or quote["volume"] is None else 0,
                   "oi": None, "oi_time": None, "last_exchange": stamp,
                   "quality": "partial_start_or_gap" if partial else "sampled"}
            self.bars[key] = bar
            self.open.add(key)
        if bar is not None:
            if traded:
                bar["high"] = max(bar["high"], quote["price"])
                bar["low"] = min(bar["low"], quote["price"])
                bar["close"] = quote["price"]
            if old and quote["volume"] is not None and old["volume"] is not None:
                delta = quote["volume"] - old["volume"]
                if delta < 0 or stamp - old["timestamp"] > 60:
                    bar["volume"] = None
                    bar["quality"] = "volume_gap"
                elif bar["volume"] is not None:
                    bar["volume"] += delta
            if row["instrument_type"] == "FUT" and quote["oi"]:
                bar["oi"] = quote["oi"]
                bar["oi_time"] = stamp
            bar["last_exchange"] = stamp
            self.dirty.add(key)
            self.touched[token] = self.touched.get(token, 0) + 1
        self.previous[token] = quote

    def batch(self, final=False):
        """Take what needs writing now: closed minutes not saved yet, and closed minutes that changed after.

        A minute is saved once, SAVE_GRACE seconds after it ends: a pure insert. The forming minute stays in
        memory (the chart and the cash quotes read it there, live_minutes.py) and is never written to disk while
        it forms: saving it on every 2 s flush rewrote about 7,000 existing rows a minute (17 Dec 2026).
        `final` (the collector stopping) also takes the forming minute, saved with closed = false as before.
        Returns plain rows (values copied now), or None. The bars stay in memory, so a failed write loses
        nothing: give the batch back with failed() and the next batch writes the latest values."""
        with self.lock:
            return self._batch(final)

    def _batch(self, final=False):
        started = time.perf_counter()
        now = time.time()
        due = lambda key: final or key[1] + 60 + SAVE_GRACE <= now
        # Only bars not yet saved as closed are looked at, so this stays small all day (it used to scan
        # every minute of the day on each flush).
        keys = [key for key in self.dirty | self.open if due(key)]
        trade_keys = [key for key in self.dirty_trades if due(key)]
        if not keys and not trade_keys:
            return None
        rows = []
        for token, minute in keys:
            b = self.bars[token, minute]
            instrument = self.selected[token]
            identity = instrument["exchange"] + ":" + instrument["tradingsymbol"]
            rows.append((identity, datetime.fromtimestamp(minute, IST), b["open"], b["high"],
                         b["low"], b["close"], b["volume"], b["oi"],
                         datetime.fromtimestamp(b["oi_time"], IST) if b["oi_time"] else None,
                         "kite_websocket", b["quality"], minute + 60 <= now,
                         datetime.fromtimestamp(b["last_exchange"], IST)))
        trades = []
        for token, minute in trade_keys:
            quantity, stamp, volume, price = self.heaviest[token, minute]
            instrument = self.selected[token]
            identity = instrument["exchange"] + ":" + instrument["tradingsymbol"]
            trades.append((identity, datetime.fromtimestamp(minute, IST), datetime.fromtimestamp(stamp, IST),
                           price, quantity, volume))
        self.dirty.difference_update(keys)
        self.dirty_trades.difference_update(trade_keys)
        self.flight.update(keys)
        self.flight_trades.update(trade_keys)
        return Batch(rows, trades, keys, trade_keys, [key for key in keys if key[1] + 60 <= now],
                     time.perf_counter() - started, len(self.bars))

    def saved(self, batch):
        with self.lock:
            self.open.difference_update(batch.closed)
            self.flight.difference_update(batch.keys)
            self.flight_trades.difference_update(batch.trade_keys)

    def failed(self, batch):
        """A write failed and was rolled back: its minutes are written again with the next batch."""
        with self.lock:
            self.dirty.update(batch.keys)
            self.dirty_trades.update(batch.trade_keys)
            self.flight.difference_update(batch.keys)
            self.flight_trades.difference_update(batch.trade_keys)

    def flush(self, target, force=False):
        """Hand changed minutes to the Writer thread, or write them here when given a database connection."""
        if isinstance(target, Writer):
            target.hand_over(self)
            return
        batch = self.batch(final=force)
        if batch is None:
            return
        try:
            write_batch(target, batch)
        except BaseException:
            self.failed(batch)
            raise
        self.saved(batch)


class Batch:
    __slots__ = ("rows", "trades", "keys", "trade_keys", "closed", "build_seconds", "day_bars", "handed")

    def __init__(self, rows, trades, keys, trade_keys, closed, build_seconds, day_bars):
        self.rows, self.trades, self.keys, self.trade_keys, self.closed = rows, trades, keys, trade_keys, closed
        self.build_seconds, self.day_bars = build_seconds, day_bars
        self.handed = time.perf_counter()


def write_batch(db, batch):
    """One transaction: every row of the batch is saved, or none is."""
    started = time.perf_counter()
    rows, trades = batch.rows, batch.trades
    db.execute("BEGIN")
    try:
        if rows:
            db.execute("""INSERT INTO market.bars_1m
                SELECT unnest(?::VARCHAR[]), unnest(?::TIMESTAMPTZ[]),
                       unnest(?::DECIMAL(18,6)[]), unnest(?::DECIMAL(18,6)[]),
                       unnest(?::DECIMAL(18,6)[]), unnest(?::DECIMAL(18,6)[]),
                       unnest(?::BIGINT[]), unnest(?::BIGINT[]), unnest(?::TIMESTAMPTZ[]),
                       unnest(?::VARCHAR[]), unnest(?::VARCHAR[]), unnest(?::BOOLEAN[]),
                       unnest(?::TIMESTAMPTZ[])
                ON CONFLICT (instrument_id, bar_start, source) DO UPDATE SET
                  open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
                  volume=excluded.volume, open_interest=excluded.open_interest,
                  oi_observed_at=excluded.oi_observed_at, quality=excluded.quality,
                  closed=excluded.closed, last_observed_at=excluded.last_observed_at
                """, [list(column) for column in zip(*rows)])
        if trades:
            db.execute("""INSERT INTO market.live_heaviest_trade_1m AS saved
                SELECT unnest(?::VARCHAR[]), unnest(?::TIMESTAMPTZ[]), unnest(?::TIMESTAMPTZ[]),
                       unnest(?::DECIMAL(18,6)[]), unnest(?::BIGINT[]), unnest(?::BIGINT[])
                ON CONFLICT (instrument_id, bar_start) DO UPDATE SET
                    trade_time=excluded.trade_time, price=excluded.price,
                    quantity=excluded.quantity, session_volume=excluded.session_volume
                WHERE excluded.quantity > saved.quantity OR excluded.quantity = saved.quantity
                    AND (excluded.trade_time, excluded.session_volume) < (saved.trade_time, saved.session_volume)
                """, [list(column) for column in zip(*trades)])
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    if REVISIONS is not None:
        # After the commit, never before (see revisions.py).
        REVISIONS.saved_live(max((row[1] for row in rows if row[11]), default=None))
    if RECORDER is not None:
        # build = taking the rows on the WebSocket thread; wait = handed over until the write began;
        # write = the transaction. Only `build` ever holds up tick reading.
        RECORDER.record("collector", "flush", time.perf_counter() - batch.handed + batch.build_seconds,
                        {"build": batch.build_seconds, "wait": started - batch.handed,
                         "write": time.perf_counter() - started},
                        rows=len(rows), trades=len(trades), day_bars=batch.day_bars)


class Writer:
    """Saves the collector's minutes on its own thread, so a slow commit never stops the WebSocket being read.

    Failure model:
    - One batch is written at a time. While it is written, ticks keep updating the bars in memory, and the
      next batch takes the latest values. So nothing queues up: memory is bounded by the day's bars.
    - Closed minutes are never dropped. A failed commit rolls back, its minutes go back to the builder, and
      they are written again after a pause of 2, 4, 8 ... up to 30 s.
    - Failures are reported: a console line on the first failure and on recovery, and `write_errors`,
      `last_write_error` and `last_write_ok_ist` in the collector status file.
    - If the process stops before a write succeeds, those minutes are not on disk. Kite minute history
      fills them on the next backfill pass, as it does for any WebSocket gap.
    """

    def __init__(self, db, name="kite-writer"):
        self.db = db
        self.lock = Condition()
        self.pending = None
        self.finished = []
        self.closing = False
        self.failures = 0
        self.retry_at = 0.0
        self.last_error = None
        self.last_ok = None
        self.thread = Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def hand_over(self, builder):
        """Called on the WebSocket thread: settle finished writes, then pass on the next batch if idle."""
        self._settle(builder)
        with self.lock:
            if self.pending is not None or self.closing or time.monotonic() < self.retry_at:
                return
        batch = builder.batch()
        if batch is None:
            return
        with self.lock:
            self.pending = batch
            self.lock.notify()

    def _settle(self, builder):
        with self.lock:
            finished, self.finished = self.finished, []
        for batch, error in finished:
            if error is None:
                builder.saved(batch)
            else:
                builder.failed(batch)

    def _run(self):
        while True:
            with self.lock:
                while self.pending is None and not self.closing:
                    self.lock.wait()
                batch = self.pending
                if batch is None:
                    return
            error = None
            try:
                # Highest priority: background work pauses while a collector write runs (admission.py).
                with ADMISSION.working("ingest") if ADMISSION is not None else nullcontext():
                    write_batch(self.db, batch)
            except Exception as exc:  # reported in status; the minutes are retried
                error = exc
            with self.lock:
                self.pending = None
                self.finished.append((batch, error))
                self._outcome(error)
                self.lock.notify_all()

    def _outcome(self, error):
        if error is None:
            if self.failures:
                print(f"Collector writes recovered after {self.failures} failed attempt(s).", flush=True)
            self.failures, self.retry_at, self.last_ok = 0, 0.0, datetime.now(IST)
            return
        self.failures += 1
        self.last_error = type(error).__name__
        self.retry_at = time.monotonic() + min(30, 2 ** self.failures)
        if self.failures == 1:
            print(f"Collector write failed ({self.last_error}). Minutes stay in memory and are retried.", flush=True)

    def status(self):
        with self.lock:
            return {"write_errors": self.failures, "last_write_error": self.last_error,
                    "last_write_ok_ist": self.last_ok.isoformat(timespec="seconds") if self.last_ok else None}

    def close(self, builder, timeout=60):
        """Finish the write in progress, stop the thread, then write what is left on this thread."""
        with self.lock:
            self.closing = True
            self.lock.notify_all()
        self.thread.join(timeout)
        if self.thread.is_alive():
            print("The collector's last write did not finish in time; Kite history will fill any missing minutes.",
                  flush=True)
            return False
        self._settle(builder)
        for attempt in range(3):
            try:
                builder.flush(self.db, force=True)  # the forming minute too: nothing stays only in memory
                return True
            except Exception as exc:
                self.last_error = type(exc).__name__
                time.sleep(1 + attempt)
        print(f"Final collector write failed ({self.last_error}); Kite history will fill the missing minutes.",
              flush=True)
        return False


def trade_rank(quantity, timestamp, session_volume):
    """Largest reported trade first, earliest exchange observation on ties."""
    return quantity, -timestamp, -session_volume


def create_database():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect(str(DB))
    db.execute("SET TimeZone='Asia/Kolkata'")
    db.execute("SET threads=4")
    db.execute("CREATE SCHEMA IF NOT EXISTS market")
    db.execute("""CREATE TABLE IF NOT EXISTS market.instruments (
        instrument_id VARCHAR PRIMARY KEY, instrument_token BIGINT, exchange VARCHAR,
        trading_symbol VARCHAR, instrument_type VARCHAR, expiry DATE, lot_size INTEGER,
        mapped_on DATE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS market.bars_1m (
        instrument_id VARCHAR, bar_start TIMESTAMPTZ,
        open DECIMAL(18,6), high DECIMAL(18,6), low DECIMAL(18,6), close DECIMAL(18,6),
        volume BIGINT, open_interest BIGINT, oi_observed_at TIMESTAMPTZ,
        source VARCHAR, quality VARCHAR, closed BOOLEAN, last_observed_at TIMESTAMPTZ,
        PRIMARY KEY(instrument_id, bar_start, source))""")
    db.execute("""CREATE TABLE IF NOT EXISTS market.live_heaviest_trade_1m (
        instrument_id VARCHAR, bar_start TIMESTAMPTZ, trade_time TIMESTAMPTZ,
        price DECIMAL(18,6), quantity BIGINT, session_volume BIGINT,
        PRIMARY KEY(instrument_id, bar_start))""")
    return db

def save_instruments(db, selected):
    values = [(r["exchange"] + ":" + r["tradingsymbol"], token, r["exchange"], r["tradingsymbol"],
               r["instrument_type"], r["expiry"] or None, int(r["lot_size"]), datetime.now(IST).date())
              for token, r in selected.items()]
    db.executemany("INSERT OR REPLACE INTO market.instruments VALUES (?,?,?,?,?,?,?,?)", values)
    if REVISIONS is not None:
        REVISIONS.saved_instruments()

class TokenRefused(login.CheckError):
    """Kite refused the live token (16 Dec 2026): an expired or revoked session. Retrying with the same token can never
    succeed, so the collector stops and says so; a new Kite sign-in restarts it (control/services.py)."""


def refused_status(exc):
    """The HTTP status of a refused WebSocket handshake when it means the token is not accepted (401 or 403), else
    None. websockets 14+ raises InvalidStatus with .response.status_code; older versions InvalidStatusCode with
    .status_code. Any other failure (a dropped connection, a timeout, a 5xx) is not a refusal and reconnects."""
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "status_code", None)
    return code if code in (401, 403) else None


def collect(api_key, token, selected, missing, db, until, halt=None):
    """Collect until `until`, the stop file, or `halt` (an Event set by the Control Centre's Stop); then save."""
    builder = MinuteBuilder(selected)
    writer = Writer(db)
    if LIVE is not None:
        LIVE.attach(builder)  # the chart reads minutes not saved yet (live_minutes.py)
    reconnects = 0
    connected = False
    next_flush = next_status = next_print = 0
    stop = ROOT / "runtime" / "stop_collection"
    if stop.exists():
        raise login.CheckError("A stop_collection file exists. Remove it to start a new collection.")
    url = "wss://ws.kite.trade/?" + urlencode({"api_key": api_key, "access_token": token})
    def progress(stage, **extra):
        status(stage, subscribed=len(selected), instruments_seen=len(builder.received),
               minute_rows=len(builder.bars), updates=builder.updates, reconnects=reconnects,
               missing_mappings=missing, never_seen=[r["tradingsymbol"] for k,r in selected.items()
                                                     if k not in builder.received],
               last_exchange_ist=datetime.fromtimestamp(builder.last_exchange, IST).isoformat()
               if builder.last_exchange else None, database=str(DB), until_ist=until.isoformat(),
               unsaved_minutes=len(builder.dirty), **writer.status(), **extra)
    try:
        while datetime.now(IST) < until and not stop.exists() and not (halt and halt.is_set()):
            try:
                progress("connecting")
                with connect(url, open_timeout=10, close_timeout=3, max_queue=512) as socket:
                    socket.send(json.dumps({"a": "subscribe", "v": list(selected)}))
                    socket.send(json.dumps({"a": "mode", "v": ["full", list(selected)]}))
                    builder.trade_stream_from = int(time.time())
                    connected = True
                    last_message = time.monotonic()
                    progress("collecting")
                    while datetime.now(IST) < until and not stop.exists() and not (halt and halt.is_set()):
                        try:
                            message = socket.recv(timeout=1)
                            last_message = time.monotonic()
                        except TimeoutError:
                            message = None
                        if time.monotonic() - last_message > 30:
                            raise ConnectionError("No server heartbeat")
                        if isinstance(message, bytes):
                            for quote in decode(message):
                                builder.accept(quote, time.time())
                        elif isinstance(message, str) and json.loads(message).get("type") == "error":
                            raise login.CheckError("Kite reported a stream error. Re-login may be needed.")
                        now = time.monotonic()
                        if now >= next_flush:
                            builder.flush(writer)
                            next_flush = now + 2
                        if now >= next_status:
                            progress("collecting")
                            next_status = now + 10
                        if now >= next_print:
                            print(f"{datetime.now(IST):%H:%M:%S} | {len(builder.received)}/{len(selected)} instruments"
                                  f" | {len(builder.bars)} minute rows | reconnects {reconnects}", flush=True)
                            next_print = now + 30
            except (OSError, TimeoutError, ConnectionError) as exc:
                connected = False
                builder.disconnected()
                reconnects += 1
                builder.flush(writer)
                progress("reconnecting", error_type=type(exc).__name__)
                (halt.wait if halt else time.sleep)(min(2 * reconnects, 15))
            except Exception as exc:
                code = refused_status(exc) if type(exc).__module__.startswith("websockets") else None
                if code:
                    # never print the exception: its request line carries the authenticated URL
                    raise TokenRefused(f"Kite refused the live token (HTTP {code}): sign in to Kite again.") from None
                if type(exc).__module__.startswith("websockets"):
                    connected = False
                    builder.disconnected()
                    reconnects += 1
                    builder.flush(writer)
                    progress("reconnecting", error_type=type(exc).__name__)
                    (halt.wait if halt else time.sleep)(min(2 * reconnects, 15))
                else:
                    raise
    except KeyboardInterrupt:
        print("Stopping and saving collected candles.", flush=True)
    finally:
        writer.close(builder)
        if LIVE is not None:
            LIVE.detach(builder)
        db.execute("CHECKPOINT")
    progress("stopped", reason="scheduled_end" if datetime.now(IST) >= until else "user_stop")
    print("Collection saved to " + str(DB), flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--until", default="16:00", help="Automatic stop today in IST (HH:MM)")
    args = parser.parse_args()
    hour, minute = map(int, args.until.split(":"))
    until = datetime.now(IST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if until <= datetime.now(IST):
        print("The requested stop time has already passed.")
        return 2
    status("waiting_for_sign_in")
    try:
        with create_database() as db, requests.Session() as session:
            session.headers["X-Kite-Version"] = "3"
            api_key, token = login.sign_in(session)
            status("loading_instruments")
            selected, missing = instruments(session)
            save_instruments(db, selected)
            print(f"Subscribing to {len(selected)} instruments. Missing mappings: {len(missing)}", flush=True)
            collect(api_key, token, selected, missing, db, until)
        return 0
    except KeyboardInterrupt:
        status("interrupted")
        return 130
    except Exception as exc:
        # Never print network exception messages, which may contain an authenticated URL.
        error = str(exc) if isinstance(exc, login.CheckError) else type(exc).__name__
        status("error", error=error)
        print("Collector stopped: " + error, flush=True)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
