"""Finished sessions, built once and kept on disk, so the date menu opens any earlier day at once.

A session before today changes only when what it is built from changes: the minutes of the 110 days up to it
(a Kite correction), the NSE end-of-day and delivery rows of those days, the instrument map, the settings in
config/, or the code. Each kept reply is filed under a fingerprint of exactly those inputs. A pick in the date
menu therefore reads a file (milliseconds), also after a restart, and any change to an input builds it once more.

Before this, every earlier day was rebuilt from 100 days of minutes on each first pick (5 to 18 s on a
237-session test database, longer on the laptop), shared one dashboard slot with today's board, and gave up
with "server busy" after 8 s. Only about 16 built days fitted in the in-memory reply cache (64 MB).

Files: runtime/days/<date>/<product>.<fingerprint>.json.gz, one per product and day; saving a newer one removes
the older. Deleting the folder is always safe: days are built again when asked for.
"""
from datetime import date, time, timedelta
import gzip
import hashlib
import json
from pathlib import Path
from threading import Lock
from uuid import uuid4

from market_pulse import perf
from market_pulse.connectors.kite import history

# Products of a whole market day (no stock chosen). /api/strategy reads tonight's file, not the day's data, and the
# daily-only products are cheap: neither is kept here.
STORED = {"/api/day", "/api/oic", "/api/momentum", "/api/market", "/api/scan"}
# Days of minutes and of NSE rows each day is built from (market_view.DashboardData: 100 and 110 days).
WINDOW_DAYS = 110
# Inputs read by day (table, date column) and whole (small reference tables).
BY_DAY = (("clean", "stock_eod_1d"), ("clean", "futures_1d"), ("clean", "index_eod_1d"), ("ref", "trading_day"),
          ("market", "delivery_sessions"), ("market", "delivery_pct"), ("market", "nse_delivery_files"),
          ("market", "nse_delivery_observations"))
WHOLE = (("ref", "fo_expiry"), ("market", "instruments"), ("market", "instrument_underlying"))


def product(path, args, today):
    """(day, name) when this request is a finished day's market-wide product, else None."""
    if path not in STORED or args.get("overview") == ["1"] or args.get("sym") or args.get("symbol"):
        return None
    try:
        day = date.fromisoformat((args.get("day") or args.get("date") or [""])[0])
    except ValueError:
        return None
    if day >= today:
        return None
    query = sorted((key, value) for key, value in args.items() if key != "revision")
    tag = hashlib.sha256(json.dumps([path, query]).encode()).hexdigest()[:10]
    return day, f"{path.rsplit('/', 1)[1]}-{tag}"


def quiet(now):
    """True outside the trading session (with 15 minutes either side), when filling earlier days costs the live
    collector nothing."""
    day = now.date()
    if not history.regular_day(day):
        return True
    opening = history.session_time(day, time(9, 0))
    closing = history.session_time(day, history.regular_close(day, futures=True)) + timedelta(minutes=15)
    return not opening <= now < closing


def settings_digest(root):
    """The settings files a day is built with (config/*.json and *.csv), by name, size and change time."""
    digest = hashlib.sha256()
    folder = Path(root) / "config"
    for path in sorted(folder.glob("*")) if folder.is_dir() else ():
        if path.suffix in {".json", ".csv"}:
            stat = path.stat()
            digest.update(f"{path.name}\0{stat.st_size}\0{stat.st_mtime_ns}\0".encode())
    return digest.hexdigest()


def build_parts(root=None):
    """The code and settings a day is built with. The RVOL contract this process computes joins them only when it
    is not 1 (15 Dec 2026), so contract 1 keeps the same fingerprints, and a day stored by a process that had not
    yet re-read config/dashboard_rules.json after the contract was switched is refiled after the restart."""
    from market_pulse.web.market_view import rvol_contract  # here, not at the top: market_view is the heavy module
    contract = rvol_contract()
    parts = [perf.BUILD, settings_digest(root or history.collector.ROOT)]
    return parts if contract == 1 else [*parts, f"rvol_contract={contract}"]


def fingerprint(db, day, root=None):
    """A short hash of everything the day's products are built from (see the module notes). About 20 ms."""
    first = day - timedelta(days=WINDOW_DAYS)
    tables = {(schema, name) for schema, name in db.execute(
        "SELECT table_schema, table_name FROM information_schema.tables").fetchall()}
    parts = build_parts(root)
    # Every writer of a minute sets last_observed_at to its own time, so a correction raises the maximum.
    parts.append(db.execute("""
        SELECT count(*), max(last_observed_at) FROM market.bars_1m WHERE bar_start >= ? AND bar_start < ?
    """, [history.session_time(first, time.min), history.session_time(day + timedelta(days=1), time.min)]).fetchone())
    for schema, name in BY_DAY:
        if (schema, name) in tables:
            parts.append(db.execute(f"SELECT count(*), bit_xor(hash(t)) FROM {schema}.{name} t "
                                    "WHERE trade_date BETWEEN ? AND ?", [first, day]).fetchone())
    for schema, name in WHOLE:
        if (schema, name) in tables:
            parts.append(db.execute(f"SELECT count(*), bit_xor(hash(t)) FROM {schema}.{name} t").fetchone())
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def mark_key(day, counters, root=None):
    """What a day's fingerprint can change with, from counters kept in memory (revisions.py): every writer of the
    minutes, NSE rows, delivery rows and instrument map bumps one after its COMMIT, and history_through(day)
    moves only for a Kite change on that day or before it. The settings and code are re-read (no SQL)."""
    return (day, counters.process, counters.history_through(day), counters.eod, counters.delivery,
            counters.instruments, tuple(build_parts(root)))


# Sessions whose fingerprint the warm-up computes after start-up, newest first.
WARM_DAYS = 30


class DayStore:
    def __init__(self, folder, root=None):
        self.folder = Path(folder)
        self.root = root
        self.lock = Lock()
        self.reads = self.writes = 0
        # Fingerprints already computed in this process, by mark_key (17 Dec 2026): a repeat pick of the same day
        # runs no SQL. One entry per day; a new key replaces the day's older one.
        self.marks = {}
        self.mark_hits = self.mark_misses = 0

    def path(self, day, name, mark):
        return self.folder / day.isoformat() / f"{name}.{mark}.json.gz"

    def fingerprint(self, db, day):
        return fingerprint(db, day, self.root)

    def known(self, day, counters):
        """The day's fingerprint when its inputs have not changed since it was computed, else None. No SQL."""
        key = mark_key(day, counters, self.root)
        with self.lock:
            kept = self.marks.get(day)
        if kept is not None and kept[0] == key:
            self.mark_hits += 1
            return kept[1]
        return None

    def mark(self, day, counters, connect):
        """The day's fingerprint: from memory when its key is unchanged, else computed once with SQL on a cursor
        from `connect()` (a context manager). `counters` must be frozen before that read (revisions.py)."""
        mark = self.known(day, counters)
        if mark is not None:
            return mark
        key = mark_key(day, counters, self.root)
        with connect() as conn:
            conn.execute("BEGIN TRANSACTION")
            try:
                mark = fingerprint(conn, day, self.root)
            finally:
                conn.execute("COMMIT")
        with self.lock:
            self.marks[day] = (key, mark)
            self.mark_misses += 1
        return mark

    def load(self, day, name, mark):
        try:
            body = gzip.decompress(self.path(day, name, mark).read_bytes())
        except (OSError, EOFError, gzip.BadGzipFile):
            return None
        self.reads += 1
        return body

    def save(self, day, name, mark, body):
        """Keep `body` for this day and product; returns it unchanged. A failed write only loses the shortcut."""
        target = self.path(day, name, mark)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            pending = target.with_name(f"{target.name}.{uuid4().hex}.part")
            try:
                pending.write_bytes(gzip.compress(body, compresslevel=5))
                with self.lock:
                    pending.replace(target)
                    for older in target.parent.glob(f"{name}.*.json.gz"):
                        if older != target:
                            older.unlink(missing_ok=True)
                    self.writes += 1
            finally:
                pending.unlink(missing_ok=True)
        except OSError:
            pass
        return body

    def has(self, day, name, mark):
        return self.path(day, name, mark).exists()
