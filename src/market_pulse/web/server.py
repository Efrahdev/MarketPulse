"""Local dashboard and data API for the in-process DuckDB owner."""
from bisect import bisect_left, bisect_right
import base64
from collections import OrderedDict
from datetime import date, datetime, time, timedelta
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic, perf_counter
from urllib.parse import parse_qs, urlsplit

from market_pulse.calculations.main_oi import REQUIRED_HITS, SLOT_MINUTES, main_indicator
from market_pulse.calculations.pine_indicators import aggregate, bucket_start, indicators, oi_of
from market_pulse.connectors.kite import history
from market_pulse.connectors.kite.collector import trade_rank
from market_pulse.nse import inbox, pipeline, readings
from market_pulse.storage import delivery_upload
from market_pulse.web.bar_store import BarStore, cutoff as bar_cutoff
from market_pulse.web.participation import Participation, universes as participation_universes
from market_pulse.web.shared_reads import ReadBusy, SharedReads
from market_pulse import market_calendar, perf
from market_pulse.admission import ADMISSION
from market_pulse.live_minutes import LIVE
from market_pulse.revisions import REVISIONS
from market_pulse.web import day_store, legacy_view, plans
from market_pulse.nse.common import cfg as strategy_settings
from market_pulse.web.market_view import (DailyData, DashboardData, MarketHistory, PastFold, SlotIndex, available_dates,
                                          available_table, configured_symbols, reference, watchlist)
from market_pulse.web.prebuild import PREBUILT, Prebuild
from market_pulse.intelligence import api as rotation_api
from market_pulse.intelligence import atlas
from market_pulse.intelligence.engine import Engine as RotationEngine

STATIC = Path(__file__).with_name("static")
LEGACY_STATIC = STATIC / "legacy"
INTERVALS = {1, 3, 5, 15, 30, 75}
# Seconds server_close waits for every database cursor to close (busy ones interrupted) before joining requests.
QUIESCE_SECONDS = 20
DASHBOARD_PAGES = ("/", "/scan", "/sectors", "/stocks", "/setup", "/eod")
ASSETS = {page: ("legacy/index.html", "text/html") for page in DASHBOARD_PAGES}
ASSETS.update({
    "/chart": ("chart/index.html", "text/html"), "/preview": ("chart/index.html", "text/html"),
    "/chart/app.js": ("chart/app.js", "text/javascript"), "/chart/app.css": ("chart/app.css", "text/css"),
    "/chart/layout.js": ("chart/layout.js", "text/javascript"),
    "/vendor/lightweight-charts.js": ("vendor/lightweight-charts.js", "text/javascript"),
    "/watchlist.js": ("watchlist.js", "text/javascript"),
    "/perf.js": ("perf.js", "text/javascript"),
})
def rotation_location(args):
    """/rotation?clock=daily&date=2026-12-03 -> /#rotation?day=live|2026-12-03&clk=daily (the dashboard's address)."""
    from urllib.parse import quote
    out = []
    date = (args.get("date") or [""])[0]
    if len(date) == 10 and date[4] == "-" and date[7] == "-" and date.replace("-", "").isdigit():
        out.append("day=live|" + date)
    clock = (args.get("clock") or [""])[0]
    if clock in ("daily", "intraday"):
        out.append("clk=" + clock)
    view = (args.get("view") or [""])[0]
    if view in ("radar", "explorer", "candidates"):
        out.append("v=" + view)
    return "/#rotation" + ("?" + "&".join(quote(x, safe="=|-") for x in out) if out else "")


# Chart files rarely change: the browser revalidates them with an ETag instead of downloading again.
CACHED_ASSETS = {"/chart/app.js", "/chart/layout.js", "/chart/app.css", "/vendor/lightweight-charts.js", "/watchlist.js", "/perf.js"}
# Pages carry the build id of this process, so an open tab can tell when the server it talks to changed.
BUILD_META = f'<meta name="mp-build" content="{perf.BUILD}">'.encode()
_asset_cache = {}


def asset_bytes(name):
    path = STATIC / name
    stamp = path.stat().st_mtime_ns
    hit = _asset_cache.get(name)
    if hit is None or hit[0] != stamp:
        content = path.read_bytes()
        hit = _asset_cache[name] = (stamp, content, '"' + hashlib.sha256(content).hexdigest()[:20] + '"')
    return hit[1], hit[2]
for asset in LEGACY_STATIC.rglob("*"):
    if asset.is_file() and asset.suffix in {".css", ".js", ".woff2"}:
        ASSETS["/static/" + asset.relative_to(LEGACY_STATIC).as_posix()] = (
            asset.relative_to(STATIC).as_posix(), mimetypes.guess_type(asset)[0] or "application/octet-stream"
        )
_theme_script = (LEGACY_STATIC / "index.html").read_text(encoding="utf-8").split("<script>", 1)[1].split("</script>", 1)[0]
THEME_HASH = base64.b64encode(hashlib.sha256(_theme_script.encode()).digest()).decode()


def list_instruments(db):
    return [dict(zip(("id", "symbol", "underlying", "type", "expiry"), row)) for row in db.execute("""
        SELECT i.instrument_id, i.trading_symbol, u.underlying, i.instrument_type, i.expiry
        FROM market.instruments i JOIN market.instrument_underlying u USING (instrument_id)
        WHERE u.mapped_on=(SELECT max(mapped_on) FROM market.instrument_underlying)
          AND (i.expiry IS NOT NULL OR i.exchange='NSE'
               AND (i.instrument_type='EQ' OR u.underlying IN ('NIFTY','BANKNIFTY')))
        ORDER BY u.underlying, i.expiry NULLS FIRST
    """).fetchall()]


def coverage(db):
    return dict(zip(("requests", "failed_requests", "missing_minutes", "missing_oi_rows",
                     "latest_completed_api_bar"), db.execute("""
        WITH latest AS (
            SELECT * FROM market.history_requests
            QUALIFY row_number() OVER (
                PARTITION BY instrument_id, range_start ORDER BY fetched_at DESC)=1
        )
        SELECT count(*), count(error), coalesce(sum(missing_minutes),0),
               coalesce(sum(missing_oi),0), max(last_candle) FROM latest
    """).fetchone()))


def continuity(db, day):
    start = history.session_time(day, time.min)
    end = start + history.DAY
    return [
        dict(zip(("instrument", "history_only", "websocket_only", "overlap", "price_differences",
                  "volume_differences", "oi_differences"), row))
        for row in db.execute("""
            WITH socket AS (
                SELECT * FROM market.bars_1m
                WHERE source='kite_websocket' AND closed AND bar_start >= ? AND bar_start < ?
            ), api AS (
                SELECT * FROM market.bars_1m
                WHERE source='kite_historical' AND bar_start >= ? AND bar_start < ?
            )
            SELECT coalesce(api.instrument_id, socket.instrument_id),
                   count(*) FILTER (WHERE socket.instrument_id IS NULL),
                   count(*) FILTER (WHERE api.instrument_id IS NULL),
                   count(*) FILTER (WHERE api.instrument_id IS NOT NULL AND socket.instrument_id IS NOT NULL),
                   count(*) FILTER (WHERE api.open IS NOT NULL AND socket.open IS NOT NULL
                        AND (api.open, api.high, api.low, api.close) !=
                            (socket.open, socket.high, socket.low, socket.close)),
                   count(*) FILTER (WHERE api.volume IS NOT NULL AND socket.volume IS NOT NULL
                        AND api.volume != socket.volume),
                   count(*) FILTER (WHERE api.open_interest IS NOT NULL AND socket.open_interest IS NOT NULL
                        AND api.open_interest != socket.open_interest)
            FROM api FULL OUTER JOIN socket USING (instrument_id, bar_start)
            GROUP BY 1 ORDER BY 1
        """, [start, end, start, end]).fetchall()
    ]


def live_trade_dots(db, instrument, interval, now, *, expiry=None, index=False):
    day = now.astimezone(history.IST).date()
    if not history.regular_day(day) or index and expiry is None:
        return {}
    start = history.session_time(day, history.OPEN)
    end = history.session_time(day, history.regular_close(day, expiry is not None, index and day == expiry))
    winners = {}
    for minute, stamp, price, quantity, volume in db.execute("""
        SELECT bar_start, trade_time, price, quantity, session_volume
        FROM market.live_heaviest_trade_1m
        WHERE instrument_id = ? AND bar_start >= ? AND bar_start < ? AND trade_time <= ?
    """, [instrument, start, end, now]).fetchall():
        candle_time = int(bucket_start(minute, interval).timestamp())
        stamp = int(stamp.timestamp())
        rank = trade_rank(quantity, stamp, volume)
        old = winners.get(candle_time)
        if old is None or rank > old[0]:
            winners[candle_time] = rank, {"price": float(price), "quantity": quantity, "time": stamp}
    return {key: trade for key, (_, trade) in winners.items()}


def candles(db, instrument, interval, now, historical_day=None, selected_slot=None, *, prices_only=False):
    read_at = now.timestamp()
    instruments = list_instruments(db)
    listing = watchlist(instruments)
    by_id = {r["id"]: {**r, "underlying": item["symbol"]} for item in listing for r in item["instruments"]}
    spec = by_id.get(instrument)
    if spec is None:
        raise ValueError("Choose an instrument from the active list.")
    if historical_day and historical_day < now.date():
        now = history.session_time(historical_day + history.DAY, time.min) - timedelta(microseconds=1)
    if selected_slot is not None:
        target_day = historical_day or now.date()
        until = history.session_time(target_day, history.OPEN) + timedelta(minutes=15 * (selected_slot + 1))
        now = min(now, until)
    contract = spec["expiry"] is not None
    symbol = spec["underlying"]
    index = symbol in ("NIFTY", "BANKNIFTY")
    if prices_only:
        # One session of OHLC can be drawn before loading indicator warm-up history.
        latest = db.execute("""
            SELECT max(bar_start) FROM market.bars_1m
            WHERE instrument_id = ? AND bar_start >= ? AND bar_start < ?
        """, [instrument, now - timedelta(days=42 if not contract else 125), now]).fetchone()[0]
        bars = []
        if latest:
            start = history.session_time(latest.astimezone(history.IST).date(), history.OPEN)
            rows = db.execute(f"""
                SELECT bar_start, open, high, low, close, volume, open_interest, closed, source
                FROM market.bars_1m WHERE instrument_id = ? AND bar_start >= ? AND bar_start < ?
                {history.PREFERRED_CANDLES} ORDER BY bar_start
            """, [instrument, start, now]).fetchall()
            for bar in aggregate(rows, interval, now, futures=contract, index_expiry=spec["expiry"] if index else None):
                bars.append({"time": int(bar.time.timestamp()), "open": bar.open, "high": bar.high,
                             "low": bar.low, "close": bar.close, "volume": bar.volume, "closed": bar.closed,
                             "oi": bar.oi if contract else None, "provisional": bar.provisional,
                             "minutes": bar.coverage, "expected": bar.expected})
        return {"instrument": spec, "bars": bars, "readAt": read_at}
    use_main = not contract and interval in REQUIRED_HITS
    legs = [i for i in instruments if i["expiry"] and i["underlying"] == symbol]
    months = {(i["expiry"].year, i["expiry"].month): i["id"] for i in legs}
    expiry_map = {i["id"]: i["expiry"] for i in legs}
    main_expiries = expiry_map
    if use_main:
        main_expiries = dict(db.execute("""
            SELECT i.instrument_id, i.expiry
            FROM market.instruments i JOIN market.instrument_underlying u USING (instrument_id)
            WHERE u.underlying = ? AND i.expiry IS NOT NULL
        """, [symbol]).fetchall())
    ids = [instrument] if contract else sorted({instrument, *expiry_map, *main_expiries})
    by_instrument = {key: [] for key in ids}
    oldest = now - timedelta(days=42) if not contract else now - timedelta(days=125)
    cycle_start = None
    if use_main:
        cycle_start = history.expiry_cycle_start(now.date(), main_expiries.values())
        warmup = history.expiry_cycle_start(now.date(), main_expiries.values(), earlier_cycles=1)
        oldest = history.session_time(min(oldest.date(), warmup), time.min)
    for identity, *row in db.execute(f"""
        SELECT instrument_id, bar_start, open, high, low, close, volume, open_interest, closed, source
        FROM market.bars_1m WHERE instrument_id IN (SELECT unnest(?::VARCHAR[]))
          AND bar_start >= ? AND bar_start < ?
        {history.PREFERRED_CANDLES}
        ORDER BY instrument_id, bar_start
    """, [ids, oldest, now]).fetchall():
        by_instrument[identity].append(row)

    def as_bars(key):
        expiry = expiry_map.get(key)
        return aggregate(by_instrument[key], interval, now, futures=expiry is not None,
                         index_expiry=expiry if index else None)

    def month_key(n):
        year, month = divmod(n, 12)
        return year, month + 1

    def first_month(day, month_legs, expiries):
        raw = day.year * 12 + day.month - 1
        actual = expiries.get(month_legs.get((day.year, day.month))) or history.monthly_expiry(day.year, day.month)
        return raw + (day > actual)

    def schedule(day, month_legs=months, expiries=expiry_map):
        if contract:
            return (instrument,)
        first = first_month(day, month_legs, expiries)
        return tuple(month_legs.get(month_key(first + offset)) or f"unavailable:{first + offset}"
                     for offset in range(2))

    price = as_bars(instrument)
    futures = {key: as_bars(key) for key in expiry_map} if not contract else {instrument: price}
    rows = indicators(price, futures, schedule, interval, contract=contract)
    if use_main and price:
        cash_slots = price if interval == SLOT_MINUTES else aggregate(by_instrument[instrument], SLOT_MINUTES, now)
        futures_slots = {
            key: aggregate(by_instrument[key], SLOT_MINUTES, now, futures=True, cash_clock=True,
                           index_expiry=expiry if index else None)
            for key, expiry in main_expiries.items()
        }
        main_months = {(expiry.year, expiry.month): key for key, expiry in main_expiries.items()}
        main = main_indicator(cash_slots, futures_slots, lambda day: schedule(day, main_months, main_expiries),
                              price, interval, now, index=index)
        for row in rows:
            row["main"] = main[row["time"]]
    if interval == 15 and not contract and rows:
        add_export(rows, price, futures, months, month_key)
    if rows and not contract and not index:
        delivery_view = DashboardData(db, listing, now.date(), now, slot=selected_slot, symbols=[symbol])
        detail = delivery_view.stock_detail(symbol)
        steps = (detail["oic"] or {}).get("steps", [])
        step_times = [step["time"] for step in steps]
        for row in rows:
            bar_start = datetime.fromtimestamp(row["time"], history.IST)
            close = min(bar_start + timedelta(minutes=interval),
                        history.session_time(bar_start.date(), history.regular_close(bar_start.date())))
            i = bisect_right(step_times, int(min(close, now).timestamp())) - 1
            row["oic"] = steps[i]["price"] if i >= 0 else None
    if rows:
        dots = live_trade_dots(db, instrument, interval, now, expiry=spec["expiry"], index=index)
        for row in rows:
            if dot := dots.get(row["time"]):
                row["heaviestTrade"] = dot
    delivery = None
    if not contract and not index:
        store = DashboardData(db, listing, now.date(), now, slot=selected_slot, symbols=[symbol]) if not rows else None
        view = store or delivery_view
        summary = view.delivery_history.get(symbol, [])[-20:]
        if summary:
            summary_days = sorted(day for (day, sym) in view.delivery if sym == symbol and day < now.date())
            delivery = {"average": sum(summary) / 20 if len(summary) == 20 else None,
                        "observations": len(summary), "through": summary_days[-1]}
    first = max(0, len(rows) - 1800)
    if cycle_start is not None:
        first = min(first, bisect_left(price, cycle_start, key=lambda bar: bar.time.date()))
    return {"instrument": spec, "readAt": read_at, "bars": rows[first:], "delivery": delivery, "mainAvailable": use_main,
            "expiryCycleStart": cycle_start}


def add_export(rows, cash, futures, months, month_key):
    last_day = cash[-1].time.date()
    start = last_day - timedelta(days=13)
    first = start.year * 12 + start.month - 1 + (start > history.monthly_expiry(start.year, start.month))
    lookup = {}
    for key, bars in futures.items():
        previous = None
        lookup[key] = {}
        for bar in bars:
            lookup[key][bar.time] = bar, previous
            if oi_of(bar):
                previous = bar
    prior_day = last_seen = None
    for row, bar in zip(rows, cash):
        day = bar.time.date()
        if day != last_seen:
            prior_day, last_seen = last_seen, day
        if not bar.closed or day < start:
            continue
        export = {"Candle ID": int(bar.time.strftime("%y%m%d%H%M") + "15"),
                  "Cash open": bar.open, "Cash high": bar.high, "Cash low": bar.low,
                  "Cash close": bar.close, "Cash volume": bar.volume,
                  "Cash max 1m volume": bar.max_child if bar.volume and bar.coverage == bar.expected else None}
        for offset in range(4):
            year, month = month_key(first + offset)
            leg, prev = lookup.get(months.get((year, month)), {}).get(bar.time, (None, None))
            prefix = f"L{offset + 1}"
            export[f"{prefix} contract"] = year * 100 + month if leg else None
            for field in ("open", "high", "low", "close", "volume"):
                export[f"{prefix} {field}"] = getattr(leg, field) if leg else None
            level = oi_of(leg)
            export[f"{prefix} OI"] = level
            export[f"{prefix} dOI"] = (level - oi_of(prev) if level and prev and prior_day
                                        and prev.time.date() >= prior_day else None)
        row["export"] = export


# Dashboard products kept until their inputs change (latency plan Phase 3), and how long at most.
SNAPSHOTS = legacy_view.DAY_DATA | {"/api/market", "/api/scan", "/api/stock", "/api/strategy", "/api/export.csv"}
SNAPSHOT_SECONDS = 3600
# Chart event stream (/api/stream): checked for new bars every STREAM_WAIT seconds (the bar store re-reads
# today's minutes at most every 0.7 s, and only when something changed); a stream lasts STREAM_SECONDS.
STREAM_WAIT, STREAM_SECONDS = 0.35, 900
DATASETS = ("screener", "first", "tracker", "footprint", "footprintTest", "export")


class ChartResults:
    """Keep recent full chart calculations so incremental and per-dataset reads reuse them."""

    def __init__(self, ttl=10, size=12):
        self.ttl, self.size = ttl, size
        self.lock = Lock()
        self.items = OrderedDict()

    def get(self, key, build):
        with self.lock:
            hit = self.items.get(key)
            if hit and hit[0] > monotonic():
                self.items.move_to_end(key)
                return hit[1]
        result = build()
        with self.lock:
            self.items[key] = (monotonic() + self.ttl, result)
            while len(self.items) > self.size:
                self.items.popitem(last=False)
        return result


def chart_view(result, dataset=None, since=None):
    """Only the requested candles and data-window set, so the browser receives a small reply."""
    bars = result["bars"]
    if since is not None:
        bars = bars[bisect_left(bars, since, key=lambda bar: bar["time"]):]
    if dataset is not None:
        drop = [name for name in DATASETS if name != dataset]
        bars = [{key: value for key, value in bar.items() if key not in drop} for bar in bars]
    return {**result, "bars": bars, "since": since}


def performance_settings():
    """config/performance.json: chart cursors and the chart memory budget (latency plan Phase 4)."""
    settings = {"chart_cursors": 1, "chart_cache_mb": 300}
    try:
        settings.update(json.loads((history.collector.ROOT / "config/performance.json").read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        pass
    return settings


def collector_status():
    try:
        return json.loads(history.collector.STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def serve(db, port, day_folder=None):
    reads = SharedReads()
    chart_results = ChartResults()
    database_path = db.execute("SELECT path FROM duckdb_databases() WHERE database_name=current_database()").fetchone()[0]
    cache_file = history.collector.ROOT / "runtime/market_history_15m.parquet"
    market_history = MarketHistory(cache_file if database_path and Path(database_path) == history.collector.DB else None)
    # Finished days built once and kept on disk (day_store.py); off for other databases unless a folder is given.
    if day_folder is None and database_path and Path(database_path) == history.collector.DB:
        day_folder = history.collector.ROOT / "runtime/days"
    days = day_store.DayStore(day_folder) if day_folder is not None else None
    small = {"/api/watchlist", "/api/symbols", "/api/version", "/api/meta", "/api/instruments", "/api/status"}
    routes = small | legacy_view.DAY_DATA | {
        "/api/chart", "/api/prices", "/api/strategy", "/api/export.csv", "/api/sessions",
        "/api/market", "/api/scan", "/api/stock", "/api/setup", "/api/eod", "/api/continuity", "/api/plans",
    }
    nightly = pipeline.Nightly(db)
    settings = performance_settings()
    bar_store = BarStore(db, cursors=settings["chart_cursors"], budget_mb=settings["chart_cache_mb"])
    participation = Participation(bar_store, participation_universes(configured_symbols(), reference().get))
    streams_closing = Event()
    slot_index = SlotIndex()
    past_fold = PastFold()
    with db.cursor() as conn:
        REVISIONS.load(conn)  # the newest stored minute, once; the version is then built from counters only

    def plan(path, args, now, counters, held=True):
        """Cache key, lane and lifetime of one reply.

        Dashboard products are kept by what they were built from (latency plan Phase 3), not for a fixed
        15 s: today's by the dashboard version, earlier days' by the change counters up to that day, and
        end-of-day products by the NSE and delivery counters. A kept reply is served until its inputs move.
        A page's request for today's product is keyed by the version pages are shown (prebuild.shown), so while
        the next version is being built it is answered with the last one built; the pre-build itself keys by
        the data's own version (`held=False`)."""
        query = tuple(sorted((k, tuple(v)) for k, v in args.items()))
        lane = "navigation" if path in small else "chart" if path == "/api/chart" else "dashboard"
        if path in {"/api/scan", "/api/eod", "/api/setup"}:
            lane = path.rsplit("/", 1)[1]
        elif path == "/api/prices":
            lane = "price"
        elif path == "/api/day" and args.get("overview") == ["1"] and (
                args.get("day") or args.get("date") or [str(now.date())])[0] == str(now.date()):
            lane = "overview"
        elif day_store.product(path, args, now.date()):
            lane = "past"  # an earlier day from the date menu: never queued behind today's board
        inputs = None
        if path in SNAPSHOTS:
            try:
                day = date.fromisoformat((args.get("day") or args.get("date") or [str(now.date())])[0])
            except ValueError:
                day = None  # read_data answers 400
            if path in legacy_view.DAILY_ONLY:
                inputs = ("eod", counters.eod, counters.delivery, counters.instruments, counters.process)
            elif day == now.date():
                version = legacy_view.version(db, now, nightly.revision, counters)
                inputs = ("today", prebuild.shown(version) if held else version)
            elif day is not None and day < now.date():
                inputs = ("past", counters.history_through(day), counters.eod, counters.delivery,
                          counters.instruments, counters.process)
        if inputs is not None:
            ttl = SNAPSHOT_SECONDS
            # `revision` (the version the page last saw) does not change the reply: `inputs` already holds what
            # it was built from. Keyed by it, an earlier day was rebuilt (10 to 20 s) every time the version moved.
            query = tuple(item for item in query if item[0] != "revision")
        else:
            ttl = 1 if path in {"/api/prices", "/api/eod"} else 5 if path in small else 15
        return (now.date(), nightly.revision, path, query, inputs), lane, ttl

    prebuild = Prebuild(lambda path, args, now, counters: reads.get(
        *plan(path, args, now, counters, held=False), lambda: read_data(path, args, now, counters)),
        lambda now, counters: legacy_view.version(db, now, nightly.revision, counters))
    if database_path and Path(database_path) == history.collector.DB:
        perf.RECORDER.start(history.collector.ROOT / "runtime/performance")
    def read_data(path, args, now, counters):
        """One reply's bytes. `counters` were taken before the read transaction opens (revisions.py)."""
        with perf.TimedCursor(db.cursor()) as conn:
            conn.execute("BEGIN TRANSACTION")
            requested_day = args.get("day") or args.get("date")
            day = date.fromisoformat(requested_day[0]) if requested_day else now.date()
            if day > now.date():
                raise ValueError("Choose today or a previous date.")
            if path == "/api/watchlist":
                result = watchlist(list_instruments(conn))
            elif path == "/api/symbols":
                result = {"symbols": [{"sym": item["symbol"], "co": item["company"],
                                       "sector": item["sector"], "industry": item["industry"]}
                                      for item in watchlist(list_instruments(conn))]}
            elif path == "/api/meta":
                result = legacy_view.metadata(conn, now, nightly.revision, slot_index, counters)
                result["version"] = prebuild.shown(result["version"])  # the same version /api/version shows
            elif path == "/api/version":
                result = {"version": prebuild.shown(legacy_view.version(conn, now, nightly.revision, counters))}
            elif path == "/api/strategy":
                start = history.session_time(day, history.OPEN)
                end = history.session_time(day + timedelta(days=1), time.min)
                seen = conn.execute("SELECT 1 FROM market.bars_1m WHERE closed AND bar_start >= ? AND bar_start < ? LIMIT 1", [start, end]).fetchone()
                data = DashboardData(conn, watchlist(list_instruments(conn)), day, now, compact_history=True, market_history=market_history, counters=counters,
                                     past_fold=past_fold) if seen else None
                # the nightly snapshot is the newest run only: an earlier session gets it only when it is that
                # session's own run (its plans by date: /api/plans). It used to come back for every date.
                snapshot = pipeline.read_snapshot("strategy_latest.json")
                own = day == now.date() or str(snapshot.get("as_of", ""))[:10] == day.isoformat()
                result = {"nightly": snapshot if own else None, "nightly_as_of": snapshot.get("as_of"),
                          "intraday": data.live_steady() if data else None,
                           "intraday_history": data.live_steady_history() if data else [], "alerts": []}
            elif path == "/api/plans":
                # the Strategy page: the nightly run of that session, read from the run tables (web/plans.py)
                result = plans.read(conn, day, strategy_settings(), pipeline.read_snapshot("strategy_latest.json"))
            elif path == "/api/export.csv":
                data = DashboardData(conn, watchlist(list_instruments(conn)), day, now)
                result = legacy_view.export_csv(data)
            elif path in legacy_view.DAY_DATA:
                symbol = args.get("sym", [""])[0]
                listing = watchlist(list_instruments(conn))
                overview = path == "/api/day" and day == now.date() and args.get("overview") == ["1"]
                if path in legacy_view.DAILY_ONLY:
                    data = DailyData(conn, listing, day, now, symbols=[symbol] if symbol else [])
                else:
                    # past_fold: today's full board walks only today; every earlier session's walk is kept
                    # (market_view.PastFold; tests/test_phase3.py PastFoldParity compares it byte for byte). It
                    # was documented on 7 Dec but never passed here, so each 5-minute rebuild walked 100 sessions
                    # of every stock again (16 Dec 2026).
                    data = DashboardData(conn, listing, day, now, symbols=[symbol] if symbol else [],
                                         include_open_slot=path == "/api/day", overview=overview, compact_history=path == "/api/day", market_history=market_history,
                                         counters=counters, past_fold=past_fold if path == "/api/day" else None)
                result = legacy_view.day_data(path, data, symbol)
                if overview:
                    result["overview"] = True
            elif path == "/api/sessions":
                result = {"dates": available_dates(conn, now)}
            elif path in ("/api/market", "/api/scan", "/api/stock"):
                slot = int(args["slot"][0]) if args.get("slot") else None
                if slot is not None and not 0 <= slot <= 25:
                    raise ValueError("Choose a 15-minute slot inside the cash session.")
                listing = watchlist(list_instruments(conn))
                symbol = args.get("symbol", [""])[0]
                if path == "/api/stock" and not any(r["symbol"] == symbol for r in listing):
                    raise ValueError("Choose a symbol from the watchlist.")
                selected = [symbol] if path == "/api/stock" else []
                data = DashboardData(conn, listing, day, now, slot, selected, compact_history=not selected, market_history=market_history,
                                     counters=counters, past_fold=past_fold)
                if path == "/api/scan":
                    result = data.scan()
                elif selected:
                    result = data.stock_detail(symbol)
                else:
                    result = data.table(include_breadth=args.get("breadth") != ["0"])
            elif path == "/api/eod":
                result = {"snapshot": pipeline.read_snapshot("strategy_latest.json"), "pipeline": nightly.status()}
            elif path == "/api/setup":
                result = coverage(conn)
                result.update(legacy_view.setup(conn, now, nightly.status()))
                result["watchlist"] = len(watchlist(list_instruments(conn)))
                # (storedMinutes, a count over every stored minute through the source rule, went with the old
                # Setup page on 14 Dec 2026: 5 s a call on a 37 M-row database. legacy_view.received replaces it.)
                if available_table(conn, "nse_delivery_files"):
                    result["uploads"] = [dict(zip(("day", "name", "rows"), row)) for row in conn.execute("""
                        SELECT trade_date, file_name, eq_rows FROM market.nse_delivery_files
                        ORDER BY received_at DESC LIMIT 10
                    """).fetchall()]
                result["deliveryThrough"] = max((row[0] for table in ("delivery_sessions", "nse_delivery_files")
                    if available_table(conn, table)
                    for row in conn.execute(f"SELECT max(trade_date) FROM market.{table}").fetchall()
                    if row[0] is not None), default=None)
                if readings.has_eod(conn):
                    official = conn.execute("SELECT max(trade_date) FROM clean.stock_eod_1d WHERE delivery_pct IS NOT NULL").fetchone()[0]
                    result["deliveryThrough"] = max(filter(None, (result["deliveryThrough"], official)), default=None)
                for label, file in (("collector", history.collector.STATUS),
                                    ("history", history.collector.ROOT / "runtime/history_status.json")):
                    try:
                        result[label] = json.loads(file.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        result[label] = {}
            elif path == "/api/instruments":
                result = list_instruments(conn)
            elif path == "/api/status":
                result = {**coverage(conn), "collector": collector_status()}
            elif path == "/api/continuity":
                day = date.fromisoformat(args["day"][0]) if args.get("day") else datetime.now(history.IST).date()
                result = {"day": day, "instruments": continuity(conn, day)}
            elif path in ("/api/chart", "/api/prices"):
                interval = int(args.get("interval", ["5"])[0])
                if interval not in INTERVALS:
                    raise ValueError("Unsupported chart interval.")
                selected_slot = int(args["slot"][0]) if args.get("slot") else None
                if selected_slot is not None and not 0 <= selected_slot <= 25:
                    raise ValueError("Choose a 15-minute slot inside the cash session.")
                instrument = args.get("instrument", [""])[0]
                if path == "/api/prices":
                    result = candles(conn, instrument, interval, now, day, selected_slot, prices_only=True)
                else:
                    dataset = args.get("dataset", [None])[0]
                    if dataset not in (None, "main", *DATASETS):
                        raise ValueError("Unknown chart data set.")
                    since = int(args["since"][0]) if args.get("since") else None
                    # The full calculation is shared within a minute for a few seconds; each reply carries only what was asked.
                    minute = now.replace(second=0, microsecond=0)
                    full = chart_results.get((instrument, interval, day, selected_slot, minute), lambda: candles(
                        conn, instrument, interval, now, day, selected_slot))
                    result = chart_view(full, dataset, since)
            conn.execute("COMMIT")
        if path == "/api/export.csv":
            return result
        with perf.stage("json"):
            return json.dumps(result, default=str, allow_nan=False).encode()


    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, kind, content, cache="no-store", etag=None):
            self.send_response(code)
            charset = "; charset=utf-8" if kind.startswith("text/") or kind in {"application/json", "application/javascript"} else ""
            self.send_header("Content-Type", kind + charset)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", cache)
            if etag:
                self.send_header("ETag", etag)
            self.send_header("X-Market-Pulse-Build", perf.BUILD)
            timer = perf.current()
            if timer is not None:
                self.send_header("Server-Timing", timer.header())
            self.send_header("X-Content-Type-Options", "nosniff")
            frame = "'self'" if urlsplit(self.path).path == "/preview" else "'none'"
            policy = "default-src 'self'; frame-ancestors " + frame
            if urlsplit(self.path).path in {"/preview", "/chart"}:
                policy += "; style-src 'self' 'unsafe-inline'"
            if urlsplit(self.path).path in DASHBOARD_PAGES:
                policy += f"; script-src 'self' 'sha256-{THEME_HASH}'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
            self.send_header("Content-Security-Policy", policy)
            sent = perf_counter()
            try:
                self.end_headers()
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                self.close_connection = True
            if timer is not None:
                path = urlsplit(self.path).path
                kind = timer.extra.get("reply")
                perf.RECORDER.request(path + (" " + kind if kind else ""), code, len(content),
                                      timer, perf_counter() - sent)
                perf.end()

        def json(self, code, payload):
            self.reply(code, "application/json", json.dumps(payload, default=str, allow_nan=False).encode())

        def do_GET(self):
            perf.end()  # a kept-alive connection reuses this thread; start each request clean
            if self.headers.get("Host") not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                self.json(403, {"error": "This chart is available on the local computer."})
                return
            url = urlsplit(self.path)
            if url.path in ("/rotation", "/rotation/"):
                # The standalone Rotation page became the dashboard's Rotation tab (7 Dec 2026): old links land there,
                # keeping the clock and date they asked for.
                self.send_response(302)
                self.send_header("Location", rotation_location(parse_qs(url.query)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if asset := ASSETS.get(url.path):
                name, content_type = asset
                if url.path in CACHED_ASSETS:
                    content, etag = asset_bytes(name)
                    if self.headers.get("If-None-Match") == etag:
                        self.send_response(304)
                        self.send_header("ETag", etag)
                        self.send_header("X-Market-Pulse-Build", perf.BUILD)
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        return
                    self.reply(200, content_type, content, cache="no-cache", etag=etag)
                    return
                content = (STATIC / name).read_bytes()
                if content_type == "text/html":
                    content = content.replace(b"<head>", b"<head>\n  " + BUILD_META, 1)
                self.reply(200, content_type, content)
                return
            args = parse_qs(url.query)
            if url.path.startswith("/api/control/") and getattr(self.server, "control", None) is not None:
                # Control Centre status and diagnostics (control/services.py): memory only, never counted as a
                # user's request, so polling it does not hold back background work.
                self.server.control.handle(self, "GET", url)
                return
            if url.path == "/api/rotation/stream":
                self.rotation_stream()
                return
            if url.path.startswith("/api/rotation/"):
                # Read from the published snapshot in memory: no database, no calculation (intelligence/api.py).
                perf.begin()
                code, body = rotation_api.handle(url.path, args, datetime.now(history.IST).date())
                self.reply(code, "application/json", body)
                return
            if url.path == "/api/chart-quotes":
                # A single lightweight batch; no database work or chart admission.
                self.json(200, bar_store.cash_quotes())
                return
            if url.path == "/api/stream":
                # Long-lived: each update inside it counts as a user's request, never the whole stream.
                self.chart_stream(args)
                return
            perf.begin()
            if url.path in {"/api/build", "/api/perf"}:
                self.api_get(url, args)
                return
            # A user's request: background work pauses while it is computed (admission.py).
            with ADMISSION.request():
                self.api_get(url, args)

        def api_get(self, url, args):
            if url.path == "/api/build":
                self.json(200, identity())
                return
            if url.path == "/api/perf":
                try:
                    self.json(200, perf_report(args))
                except ValueError:
                    self.json(400, {"error": "Use since=<seconds> and limit=<count>."})
                return
            if url.path == "/api/bars":
                self.chart_bars(args)
                return
            if url.path == "/api/participation":
                self.chart_participation(args)
                return
            if url.path == "/api/status" and args.get("feed") == ["1"]:
                self.json(200, {"collector": collector_status()})
                return
            if url.path == "/api/pipeline/status":
                self.json(200, nightly.status())
                return
            if url.path not in routes:
                self.json(404, {"error": "Page not found."})
                return
            if url.path == "/api/version":
                # Built from the change counters only (no rows read), so it is answered fresh every time.
                prebuild.watching()
                # A new version is shown once today's products for it are built (prebuild.shown).
                self.json(200, {"version": prebuild.shown(legacy_view.version(db, datetime.now(history.IST), nightly.revision)),
                                "atlas": atlas.STORE.readiness()})
                return

            now = datetime.now(history.IST)
            # Counters first, then the read transaction: a result is never labelled newer than its data.
            counters = REVISIONS.frozen()
            key, lane, ttl = plan(url.path, args, now, counters)
            # which session and lane each reply served, in the timings (runtime/performance, /api/perf raw): a slow
            # /api/day could not be told apart as today's board, its overview or a day from the date menu
            asked = (args.get("day") or args.get("date") or [""])[0]
            if asked or url.path in SNAPSHOTS:
                perf.note("day", asked or "today")
                perf.note("lane", lane)
            if url.path in PREBUILT:
                prebuild.asked(url.path, args, now)
            try:
                body = kept_day(url.path, args, now, counters, key, lane, ttl)
                if body is None:
                    body = reads.get(key, lane, ttl, lambda: read_data(url.path, args, now, counters))
                self.reply(200, "text/csv" if url.path == "/api/export.csv" else "application/json", body)
            except ReadBusy:
                self.json(503, {"error": "Market history is being calculated. Please retry shortly."})
            except ValueError as exc:
                self.json(400, {"error": str(exc)})
            except Exception as exc:
                print(f"Dashboard request {url.path} failed ({type(exc).__name__}).", flush=True)
                self.json(500, {"error": "Market data could not be loaded."})

        def chart_participation(self, args):
            """OI participation rows for the chart's OI participation pane; see web/participation.py."""
            try:
                interval = int(args.get("interval", ["3"])[0])
                start, end = int(args["start"][0]), int(args["end"][0])
                until = None
                if args.get("day") or args.get("slot"):
                    today = datetime.now(history.IST).date()
                    day = date.fromisoformat(args["day"][0]) if args.get("day") else today
                    slot = int(args["slot"][0]) if args.get("slot") else None
                    if slot is not None and not 0 <= slot <= 25:
                        raise ValueError("Choose a 15-minute slot inside the cash session.")
                    if day != today or slot is not None:
                        until = bar_cutoff(day, slot)
                self.reply(200, "application/json", participation.reply(
                    interval, start, end, until, args.get("instrument", [None])[0]))
            except LookupError as exc:
                if isinstance(exc, KeyError):
                    self.json(400, {"error": "Give start and end."})
                else:
                    self.json(404, {"error": str(exc)})
            except ValueError as exc:
                self.json(400, {"error": str(exc)})
            except Exception as exc:
                print(f"OI participation failed ({type(exc).__name__}: {exc}).", flush=True)
                self.json(500, {"error": "OI participation could not be loaded."})

        def chart_bars(self, args):
            """Pre-built 3-, 15- and 75-minute bars; see web/bar_store.py for the reply format."""
            try:
                interval = int(args.get("interval", ["3"])[0])
                instrument = args.get("instrument", [""])[0]
                number = lambda name: int(args[name][0]) if args.get(name) else None
                until = None
                if args.get("day") or args.get("slot"):
                    today = datetime.now(history.IST).date()
                    day = date.fromisoformat(args["day"][0]) if args.get("day") else today
                    slot = number("slot")
                    if slot is not None and not 0 <= slot <= 25:
                        raise ValueError("Choose a 15-minute slot inside the cash session.")
                    if day != today or slot is not None:
                        until = bar_cutoff(day, slot)
                body = bar_store.bars(instrument, interval, version=number("version"), revision=number("revision"),
                                      before=number("before"), until=until)
                self.reply(200, "application/json", body)
            except ValueError as exc:
                self.json(400, {"error": str(exc)})
            except Exception as exc:
                print(f"Chart bars failed ({type(exc).__name__}: {exc}).", flush=True)
                self.json(500, {"error": "Chart bars could not be loaded."})

        def chart_stream(self, args):
            """Server-Sent Events for one open chart (latency plan Phase 5): the same replies as polling
            /api/bars with version and revision, pushed when they hold something new. The page falls back to
            polling if the stream fails. A stream ends after STREAM_SECONDS; the page then opens a new one."""
            try:
                interval = int(args.get("interval", ["3"])[0])
                instrument = args.get("instrument", [""])[0]
                version = int(args["version"][0]) if args.get("version") else None
                revision = int(args["revision"][0]) if args.get("revision") else None
                with ADMISSION.request():
                    first = bar_store.bars(instrument, interval, version=version, revision=revision)
            except ValueError as exc:
                self.json(400, {"error": str(exc)})
                return
            except Exception as exc:
                print(f"Chart stream failed ({type(exc).__name__}: {exc}).", flush=True)
                self.json(500, {"error": "Chart bars could not be loaded."})
                return
            self.close_connection = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Market-Pulse-Build", perf.BUILD)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                ends, ping = monotonic() + STREAM_SECONDS, 0.0
                body = first
                while not streams_closing.is_set() and monotonic() < ends:
                    if body is not None:
                        head = json.loads(body)
                        if head["kind"] == "full" or head["bars"] or head["version"] != version:
                            version, revision = head["version"], head["revision"]
                            self.wfile.write(b"data: " + body + b"\n\n")
                            self.wfile.flush()
                            ping = monotonic()
                    if monotonic() - ping >= 10:
                        self.wfile.write(b"event: ping\ndata: {}\n\n")  # lets the page see the stream is alive
                        self.wfile.flush()
                        ping = monotonic()
                    streams_closing.wait(STREAM_WAIT)
                    started = perf_counter()
                    with ADMISSION.request():
                        body = bar_store.bars(instrument, interval, version=version, revision=revision)
                    head = json.loads(body)
                    if head["kind"] == "full" or head["bars"]:
                        perf.RECORDER.record("chart", "push", perf_counter() - started, instrument=instrument,
                                             bytes=len(body), reply=head["kind"])
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                return  # the page closed or switched chart
            except Exception as exc:
                print(f"Chart stream stopped ({type(exc).__name__}).", flush=True)

        def rotation_stream(self):
            """Server-Sent Events: one `snapshot` event when the rotation engine publishes (and on connect), so an
            open /rotation page reloads only then. Ends after STREAM_SECONDS; the page opens a new one."""
            self.close_connection = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                ends, generation, ping = monotonic() + STREAM_SECONDS, None, 0.0
                while not streams_closing.is_set() and monotonic() < ends:
                    current, clocks = rotation_api.PUBLISHED.wait(generation, 2)  # short: closing never waits long
                    if current == generation and monotonic() - ping < 10:
                        continue
                    event = b"snapshot" if current != generation else b"ping"
                    payload = json.dumps({"generation": current, "clocks": clocks}, default=str).encode()
                    self.wfile.write(b"event: " + event + b"\ndata: " + payload + b"\n\n")
                    self.wfile.flush()
                    generation, ping = current, monotonic()
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                return

        def do_POST(self):
            perf.end()
            valid_hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            host = self.headers.get("Host")
            if host not in valid_hosts or self.headers.get("Origin") != "http://" + host:
                self.json(403, {"error": "Upload from the local Setup page."})
                return
            path = urlsplit(self.path).path
            if path.startswith("/api/control/") and getattr(self.server, "control", None) is not None:
                self.server.control.handle(self, "POST", urlsplit(self.path))  # Control Centre actions
                return
            if path == "/api/perf/client":
                self.client_timings()
                return
            if path == "/api/perf/chart-cursors":
                # For the Phase 4 benchmark: how many chart queries may run at once, until the next restart.
                # The lasting value is config/performance.json.
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 256:
                        raise ValueError("Invalid request length.")
                    count = json.loads(self.rfile.read(length)).get("cursors")
                    if not isinstance(count, int) or not 1 <= count <= 3:
                        raise ValueError("Send {\"cursors\": 1, 2 or 3}.")
                    self.json(200, {"cursors": bar_store.set_cursors(count)})
                except (ValueError, AttributeError) as exc:
                    self.json(400, {"error": str(exc)})
                return
            if path == "/api/pipeline/cancel":
                self.json(200, nightly.cancel())  # drops a run queued for the end of market hours
                return
            if path in {"/api/pipeline/run", "/api/capital"}:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096:
                        raise ValueError("Invalid request length.")
                    self.connection.settimeout(10)
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError("Invalid EOD request.")
                    if path == "/api/capital":
                        result = nightly.save_capital(body.get("capital"))
                    else:
                        result = nightly.start(body.get("mode"), allow_missing=body.get("allow_missing") is True,
                                               offline=body.get("offline") is True, force=body.get("force") is True)
                    self.json(200, result)
                except (ValueError, TimeoutError) as exc:
                    self.json(400, {"error": str(exc)})
                except OSError:
                    self.json(500, {"error": "The local EOD settings could not be saved."})
                return
            if path == "/api/reload-reference":
                with db.cursor() as conn:
                    entries = [row for row in watchlist(list_instruments(conn)) if not row["benchmark"]]
                reads.invalidate()
                self.json(200, {"stocks": len(entries), "sectors": len({row["sector"] for row in entries}), "overrides": 0})
                return
            if path in {"/api/ingest", "/api/delete-snapshot", "/api/delete-dataset", "/api/reset-all",
                        "/api/load-demo", "/api/remove-demo"}:
                self.json(409, {"error": "These scans are built from Zerodha candles in the operating database."})
                return
            if path != "/api/setup/delivery":
                self.json(404, {"error": "Page not found."})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= delivery_upload.MAX_BYTES:
                    raise ValueError("Choose an NSE CSV under 5 MB.")
                self.connection.settimeout(15)
                body = self.rfile.read(size)
                if len(body) != size:
                    raise ValueError("The upload was interrupted.")
                name = parse_qs(urlsplit(self.path).query).get("name", ["delivery.csv"])[0]
                with nightly.lock:
                    if nightly.worker:
                        raise ValueError("Wait for the nightly workflow before uploading a delivery report.")
                    with db.cursor() as conn:
                        result = delivery_upload.ingest(conn, body, name, datetime.now(history.IST))
                    REVISIONS.saved_delivery()
                    reads.invalidate()
                    inbox.stage_delivery(body, result["day"])
                self.json(200, result)
            except (ValueError, TimeoutError) as exc:
                self.json(400, {"error": str(exc)})
            except Exception as exc:
                print("Delivery upload failed (" + type(exc).__name__ + ").", flush=True)
                self.json(500, {"error": "Delivery upload failed. Check the local console."})

        def client_timings(self):
            """Browser timings (chart drawn, API fetch and parse, long tasks) sent in small batches."""
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768:
                    raise ValueError("Invalid request length.")
                self.connection.settimeout(5)
                items = json.loads(self.rfile.read(length))
                if not isinstance(items, list):
                    raise ValueError("Send a list of timings.")
                for item in items[:200]:
                    if not isinstance(item, dict) or not isinstance(item.get("ms"), (int, float)):
                        continue
                    name = str(item.get("n", "browser"))[:60]
                    extra = {str(k)[:20]: v for k, v in item.items()
                             if k not in {"n", "ms", "kind", "name", "seconds", "stages"}
                             and isinstance(v, (int, float, bool, str)) and len(str(v)) <= 80}
                    perf.RECORDER.record("browser", name, max(0.0, min(float(item["ms"]), 3.6e6)) / 1000, **extra)
                self.reply(204, "application/json", b"")
            except (ValueError, TimeoutError) as exc:
                self.json(400, {"error": str(exc)})

    def kept_day(path, args, now, counters, key, lane, ttl):
        """A finished day's product from runtime/days, built and filed there first if it is missing (day_store.py).
        None when the request is not one of those products."""
        kept = day_store.product(path, args, now.date()) if days is not None else None
        if kept is None:
            return None
        with perf.stage("day store"):
            mark = days.mark(kept[0], counters, db.cursor)  # SQL only when the day's inputs changed (day_store.py)
        body = days.load(*kept, mark)
        if body is not None:
            perf.note("cache", "disk")
            return body
        return reads.get(key, lane, ttl, lambda: days.save(*kept, mark, read_data(path, args, now, counters)))

    checked = {"inputs": None, "days": set(), "rest": 0.0}

    def fill_days(now=None):
        """Outside market hours: file the newest finished day that is not kept yet (one per call; the pre-build
        thread calls this when it has nothing else to do). Returns the day built, or None."""
        now = now or datetime.now(history.IST)
        if days is None or not day_store.quiet(now) or monotonic() < checked["rest"]:
            return None
        counters = REVISIONS.frozen()
        inputs = (counters.process, counters.history, counters.eod, counters.delivery, counters.instruments,
                  nightly.revision)
        if checked["inputs"] != inputs:
            checked["inputs"], checked["days"] = inputs, set()
        with db.cursor() as conn:
            sessions = sorted({day for day, _ in slot_index.rows(conn, now, nightly.revision, counters)
                               if day < now.date()} - checked["days"], reverse=True)
        for day in sessions[:20]:
            args = {"dataset": ["live"], "date": [day.isoformat()]}
            kept = day_store.product("/api/day", args, now.date())
            mark = days.mark(day, counters, db.cursor)
            checked["days"].add(day)
            if days.has(*kept, mark):
                continue
            key, lane, ttl = plan("/api/day", args, now, counters)
            with ADMISSION.background("history"):
                reads.get(key, lane, ttl, lambda: days.save(*kept, mark, read_data("/api/day", args, now, counters)))
            return day
        if not sessions:
            checked["rest"] = monotonic() + 60  # every finished day is kept: look again in a minute
        return None

    marks_stop = Event()

    def warm_marks(clock=lambda: datetime.now(history.IST), poll=60.0):
        """After start-up, at warm priority: the fingerprints of the date menu's newest WARM_DAYS finished
        sessions, so their first pick runs no SQL either. Never in market hours (it waits for them to end)."""
        while market_calendar.heavy_work_paused(clock()):
            if marks_stop.wait(poll):
                return 0
        now = clock()
        counters = REVISIONS.frozen()
        with db.cursor() as conn:
            sessions = sorted({day for day, _ in slot_index.rows(conn, now, nightly.revision, counters)
                               if day < now.date()}, reverse=True)[:day_store.WARM_DAYS]
        done = 0
        with ADMISSION.background("warm"):
            for day in sessions:
                if marks_stop.is_set() or market_calendar.heavy_work_paused(clock()):
                    break
                ADMISSION.pause("warm")
                with ADMISSION.working("warm"):
                    days.mark(day, counters, db.cursor)
                done += 1
        return done

    def identity():
        uptime = (datetime.now(history.IST) - perf.STARTED).total_seconds()
        on_disk, on_disk_age = perf.on_disk_build()  # cached: no file is read on this request (perf.py)
        return {**perf.IDENTITY, "database": database_path, "uptime_s": round(uptime),
                "chart_entries": len(bar_store.entries), "on_disk": on_disk, "on_disk_age_s": round(on_disk_age, 1),
                "chart_memory": bar_store.memory(), "participation": participation.state(), "admission": ADMISSION.state(), "live_minutes": LIVE.state(),
                "past_fold": {"hits": past_fold.hits, "misses": past_fold.misses},
                "prebuild": {"builds": prebuild.builds, "failures": prebuild.failures, "held": prebuild.held},
                "day_store": {"reads": days.reads, "writes": days.writes, "mark_hits": days.mark_hits,
                              "mark_misses": days.mark_misses} if days is not None else None,
                "revisions": {k: str(v) if k == "latest_closed" else v for k, v in REVISIONS.snapshot().items()}}

    def perf_report(args):
        since = float(args["since"][0]) if args.get("since") else None
        start = None if since is None else datetime.now().timestamp() - since
        if args.get("raw"):
            limit = min(int(args.get("limit", ["500"])[0]), 5000)
            return {"items": perf.RECORDER.items(args["raw"][0], start)[-limit:]}
        return {"build": perf.BUILD, "started": perf.IDENTITY["started"], "since_s": since,
                "summary": perf.RECORDER.summary(start)}

    class Server(ThreadingHTTPServer):
        daemon_threads = False
        # The listen backlog. The standard library's 5 overflows on Windows when start-up work keeps the accept loop
        # busy and a page asks for its style sheets and modules at once: the browser then gets 'connection refused'
        # and the dashboard shows unstyled (8 Dec 2026).
        request_queue_size = 128

        def server_close(self):
            streams_closing.set()  # open chart streams end within STREAM_WAIT, so closing never waits on them
            # Background readers stop first; one still inside a statement is interrupted by the database gate before
            # the checkpoint (storage/db_gate.py, session.py).
            marks_stop.set()
            participation.stop()
            bar_store.stop()
            prebuild.stop()
            rotation.stop()
            nightly.cancel()  # a run queued for the end of market hours does not start while the session closes
            nightly.join()
            perf.RECORDER.close()
            # Request threads are joined below; one waiting on a long read would hold that join, so every cursor is
            # closed (busy ones interrupted) first, within a time limit. Only the session's own gate has quiesce.
            quiesce = getattr(db, "quiesce", None)
            busy = None
            if quiesce is not None:
                try:
                    quiesce(QUIESCE_SECONDS)
                except Exception as exc:  # DatabaseBusy: names the threads; skip the join that would hang on them
                    busy = exc
                    self.block_on_close = False
            super().server_close()
            if busy is not None:
                raise busy

    server = Server(("127.0.0.1", port), Handler)
    server.nightly = nightly
    server.bar_store = bar_store
    server.participation = participation
    server.prebuild = prebuild
    server.past_fold = past_fold
    server.reads = reads
    server.day_store = days
    server.fill_days = fill_days
    server.warm_marks = warm_marks
    prebuild.idle = fill_days
    prebuild.start()
    # Sector rotation engine: publishes snapshots in the background at `snapshot` priority (intelligence/engine.py).
    rotation = RotationEngine(db)
    server.rotation = rotation
    rotation.start()
    try:
        with db.cursor() as conn:
            listing = watchlist(list_instruments(conn))
        # Indices first, then every stock's cash chart, so the first click on any of them is instant.
        order = sorted(listing, key=lambda item: (not item["benchmark"], item["symbol"]))
        # Waits a few seconds so Kite sign-in and start-up writes go first.
        bar_store.warm([item["instrument"] for item in order if item.get("instrument")], delay=10)
    except Exception as exc:
        print(f"Chart warm-up skipped ({type(exc).__name__}).", flush=True)
    # OI participation starts on the first request from the NIFTY 50 or NIFTY BANK chart (web/participation.py).
    if days is not None:
        def warm_marks_once():
            if marks_stop.wait(30):  # start-up work (sign-in, chart warm-up, first pages) goes first
                return
            try:
                warm_marks()
            except Exception as exc:  # only the shortcut is lost: a pick then computes its fingerprint
                print(f"Day store warm-up skipped ({type(exc).__name__}).", flush=True)
        Thread(target=warm_marks_once, name="day-store-marks", daemon=True).start()
    return server
