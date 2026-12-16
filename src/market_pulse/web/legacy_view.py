"""Translate the project's DuckDB data to the legacy dashboard's API contract."""
import csv
from datetime import date, time, timedelta
from functools import lru_cache
import json
from io import StringIO
from pathlib import Path
from statistics import mean

from market_pulse.calculations.pine_indicators import pct
from market_pulse.connectors.kite import history
from market_pulse.nse import download, pipeline, settings as nse_settings
from market_pulse.nse.readings import dates as eod_dates
from . import momentum
from .legacy_analytics import derive_stock, pack_day
from market_pulse.admission import ADMISSION
from market_pulse.revisions import REVISIONS
from .market_view import EARLIEST, INTERVAL, INDEX, slot_end, slot_rows, available_table, rules

REFERENCE = Path(__file__).with_name("legacy_reference")
DAY_DATA = {"/api/day", "/api/daily", "/api/oic", "/api/oic_daily", "/api/card", "/api/momentum"}
DAILY_ONLY = {"/api/oic_daily", "/api/momentum"}  # read end-of-day rows only (market_view.DailyData)
METRICS = {
    "price_pct": "change", "oi_pct": "oiPct", "rvol_pct": "rvol",
    "close": "price", "volume": "volume", "day_open": "dayOpen",
    "candle_open": "open", "candle_high": "high", "candle_low": "low",
    "pd_close": "previousClose", "pd_high": "previousHigh", "pd_low": "previousLow",
    "pd_vwap": "pdVwap", "vwap": "vwap",
}


@lru_cache(maxsize=None)
def read_reference(name):
    return json.loads((REFERENCE / name).read_text(encoding="utf-8-sig"))


def config():
    return {**read_reference("config.json"), "default_timeframe_min": INTERVAL, "index_symbols": INDEX}


def metrics():
    return [{**metric, "order": order, "builtin": True}
            for order, metric in enumerate(read_reference("metrics.json")["metrics"])]


def version(db, now, revision=0, counters=None):
    """Changes when the dashboard should reload its day.

    During the session it moves once per refresh step (config/dashboard_rules.json,
    dashboard_refresh_minutes) instead of on every closed minute, so the board is rebuilt a few
    times an hour rather than every minute, and whenever Kite history corrects an earlier session.
    Outside the session every stored change counts. Built from the change counters (revisions.py),
    so it reads no rows: only the first call of a process looks up the newest stored minute.
    """
    REVISIONS.load(db)
    counters = counters or REVISIONS.frozen()
    day = now.date()
    candle = None
    if history.regular_day(day):
        opening = history.session_time(day, history.OPEN)
        closing = history.session_time(day, history.regular_close(day, futures=True))
        if opening <= now < closing:
            step = timedelta(minutes=max(1, int(rules().get("dashboard_refresh_minutes", 5))))
            latest = counters.latest_closed
            if latest is not None and latest >= opening:
                candle = f"step {(latest - opening) // step} past {counters.history_through(day - timedelta(days=1))}"
    if candle is None:
        candle = f"live {counters.live} history {counters.history}"
    return f"{now.date()}|{candle}|delivery {counters.delivery}|{revision}|instruments {counters.instruments}|{counters.process}"


def metadata(db, now, revision=0, slots=None, counters=None):
    """Session list for the dashboard. `slots` (market_view.SlotIndex) keeps older days between calls."""
    counters = counters or REVISIONS.frozen()
    source_slots = slots.rows(db, now, revision, counters) if slots else slot_rows(db, EARLIEST, now)
    days = {}
    for day, slot in source_slots:
        start = history.session_time(day, history.OPEN) + timedelta(minutes=slot * INTERVAL)
        end = slot_end(day, slot)
        if start < end and (end <= now or day == now.date()):
            days.setdefault(day, []).append(end.strftime("%H:%M"))
    for day in eod_dates(db, now.date()):
        days.setdefault(day, [])
    return {
        "version": version(db, now, revision, counters), "today_ist": now.date(), "metrics": metrics(), "config": config(),
        "days": [{"dataset": "live", "date": day, "scans": len(times) if times else 1, "eod": not times,
                  "first": times[0] if times else "EOD", "last": times[-1] if times else "EOD",
                  "times": [f"{minute}/{INTERVAL}" for minute in times]} for day, times in sorted(days.items(), reverse=True)],
    }


def delta_percent(delta, average, sign):
    """One side's OI change as a % of its own average (the event yardstick). None = no reading: the change or
    its yardstick is missing. Without a yardstick a candle cannot be tested against it on either side, so a
    fall in OI is no more a "0, not unusual" addition than a rise is (16 Dec 2026: the first-paint overview,
    which reads only today, showed +0 / -0 Added / Reduced from these false zeros). With one, 0.0 is real."""
    if delta is None or not average:
        return None
    change = delta * sign
    return 0.0 if change <= 0 else 100 * change / average


def legacy_day(data):
    cfg = config()
    day = data.day
    rows = {item["symbol"]: data.intraday.get((item["symbol"], day), {}) for item in data.items}
    slots = sorted({slot for values in rows.values() for slot in values})
    if not slots:
        return close_day(data, cfg)
    scans = []
    for index, slot in enumerate(slots):
        end = slot_end(day, slot)
        minute = end.strftime("%H:%M")
        start = end - timedelta(minutes=INTERVAL)
        scans.append({"id": slot + 1, "time": minute, "tf": INTERVAL, "candles": slot + 1,
                      "forming": end > data.now,
                      "rows": sum(slot in values for values in rows.values()), "warnings": [],
                      "source": "Zerodha", "ingested_at": None, "sha": None, "comparable": index > 0,
                      "scan_id": start.strftime("%y%m%d%H%M") + str(INTERVAL),
                      "span": slot - slots[index - 1] if index else slot + 1})
    stocks, indices = [], []
    for item in data.items:
        ADMISSION.pause()
        sym = item["symbol"]
        values = rows[sym]
        if not values:
            continue
        readings = {key: [] for key in (*METRICS, "above_pd_high", "above_pd_low", "above_pd_vwap",
                                        "doi_valid", "doi_k", "oi_added_pct", "oi_reduced_pct",
                                        "avg_oi_added_k", "avg_oi_reduced_k")}
        pres = [slot in values for slot in slots]
        for slot in slots:
            snap = values.get(slot, {})
            for key, metric in METRICS.items():
                readings[key].append(snap.get(metric))
            close = snap.get("price")
            for key, field in (("high", "previousHigh"), ("low", "previousLow"), ("vwap", "pdVwap")):
                level = snap.get(field)
                readings["above_pd_" + key].append(int(close > level) if close is not None and level is not None else None)
            delta = snap.get("doi")
            readings["doi_valid"].append(int(delta is not None) if snap else None)
            readings["doi_k"].append(delta / 1000 if delta is not None else None)
            for action, field, sign in (("added", "additionAverage", 1), ("reduced", "reductionAverage", -1)):
                baseline = snap.get(field)
                readings["avg_oi_" + action + "_k"].append(baseline / 1000 if baseline else None)
                readings["oi_" + action + "_pct"].append(delta_percent(delta, baseline, sign))
        rec = {"sym": sym, "desc": item["company"] or sym, "klass": "index" if item["benchmark"] else "stock",
               "sector": item["sector"], "industry": item["industry"], "pres": pres, "m": readings,
               "d": derive_stock(readings, pres, scans, cfg)}
        (indices if item["benchmark"] else stocks).append(rec)
    return pack_day(day.isoformat(), scans, stocks, indices, data.items, cfg, metrics())


def close_day(data, cfg):
    stamp = data.day.isoformat()
    stocks, indices = [], []
    scan = {"id": f"eod:{stamp}", "time": cfg["market_close"], "tf": INTERVAL, "candles": 25,
            "warnings": [], "source": "NSE EOD", "eod": True, "ingested_at": None, "sha": None,
            "comparable": False, "scan_id": None, "span": 0}
    for item in data.items:
        sym = item["symbol"]
        days = data.eod.get(sym, {})
        row = days.get(stamp, {})
        if row.get("source") != "NSE EOD" or row.get("c") is None:
            continue
        previous = [days[d] for d in sorted(days) if d < stamp and days[d].get("source") == "NSE EOD"]
        prior = previous[-1] if previous else {}
        volumes = [v.get("v") for v in previous[-20:]]
        average_volume = mean(volumes) if len(volumes) == 20 and None not in volumes else None
        price, oi = row["c"], row.get("oi")
        values = {"price_pct": pct(price, row.get("prev_close")), "oi_pct": pct(oi, prior.get("oi")),
                  "rvol_pct": 100 * row["v"] / average_volume if average_volume and row.get("v") is not None else None,
                  "close": price, "volume": row.get("v"), "day_open": row.get("open"),
                  "pd_close": row.get("prev_close"), "pd_high": prior.get("high"), "pd_low": prior.get("low"),
                  "pd_vwap": prior.get("vwap"), "vwap": row.get("vwap")}
        for level in ("vwap", "high", "low"):
            value = prior.get(level)
            values["above_pd_" + level] = int(price > value) if value is not None else None
        readings = {k: [v] for k, v in values.items()}
        rec = {"sym": sym, "desc": item["company"] or sym, "klass": "index" if item["benchmark"] else "stock",
               "sector": item["sector"], "industry": item["industry"], "pres": [True], "m": readings,
               "d": derive_stock(readings, [True], [scan], cfg)}
        (indices if item["benchmark"] else stocks).append(rec)
    scan["rows"] = len(stocks) + len(indices)
    result = pack_day(stamp, [scan] if scan["rows"] else [], stocks, indices, data.items, cfg, metrics())
    if scan["rows"]:
        result["missing"] = []
        result["quality"][0]["unread"] = []
    return result


def daily(data, symbol):
    keys = {"open": "open", "high": "high", "low": "low", "close": "c", "prev_close": "prev_close",
            "vwap": "vwap", "vol": "v", "dq": "dq", "dp": "dp", "oi": "oi", "doi": "doi"}
    days = []
    for stamp, observation in sorted(data.eod.get(symbol, {}).items()):
        row = {"date": stamp, "expiry": date.fromisoformat(stamp) in data.expiries}
        row.update({key: observation.get(source) for key, source in keys.items()})
        days.append(row)
        for key, n in (("close", 20), ("vol", 20), ("dq", 20), ("dp", 20), ("dp", 50), ("oi", 20), ("doi", 20)):
            window = [day[key] for day in days[-n:]]
            suffix = "_ma50" if n == 50 else "_ma"
            row[key + suffix] = (mean(abs(v) for v in window) if key == "doi" else mean(window)
                                 ) if len(window) == n and None not in window else None
    return {"symbol": symbol, "n": 20, "ma": 20, "days": days[-20:],
            "has_ohl": any(row["open"] is not None for row in days[-20:])}


def oic(data, symbol):
    result = data.stock_detail(symbol)["oic"]
    if not result:
        return {"sym": symbol, "found": False, "steps": []}
    steps = {step["time"]: step["price"] for step in result["steps"]}
    day_points = data.points.get(symbol, {}).get(data.day.isoformat(), [])
    readings = [{"k": point["k"], "oic": steps[point["time"]]} for point in day_points if point["time"] in steps]
    if day_points:
        before = [step["price"] for step in result["steps"] if step["time"] < day_points[0]["time"]]
        if before:
            readings.insert(0, {"k": 0, "oic": before[-1]})
    return {"sym": symbol, "found": bool(readings), "steps": readings}


def card(data, symbol):
    today = []
    for slot, row in data.intraday.get((symbol, data.day), {}).items():
        today.append({"time": slot_end(data.day, slot).strftime("%H:%M"), "close": row["price"],
                      "price_pct": row["change"], "vwap": row["vwap"], "pd_high": row["previousHigh"],
                      "pd_low": row["previousLow"], "oi_pct": row["oiPct"], "rvol_pct": row["rvol"]})
    weekly = pipeline.read_snapshot("weekly_cards.json").get("stocks", {}).get(symbol)
    strategy = pipeline.read_snapshot("strategy_latest.json")
    signals = [card for key in ("act", "watch") for card in strategy.get(key, []) if card["symbol"] == symbol]
    return {"symbol": symbol, "tv_symbol": symbol, "today_date": data.day, "today": today,
            "today_interval": INTERVAL, "weekly": weekly, "signals": signals}


def day_data(path, data, symbol):
    if path == "/api/day":
        return legacy_day(data)
    if path == "/api/daily":
        return daily(data, symbol)
    if path == "/api/oic":
        return oic(data, symbol)
    if path == "/api/card":
        return card(data, symbol)
    if path == "/api/oic_daily":
        return momentum.daily_oic(data, symbol, config())
    return momentum.board(data, config())


def export_csv(data):
    board = legacy_day(data)
    columns = sorted({name for stock in (*board["stocks"], *board["benchmarks"]) for name in stock["m"]})
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["trading_date", "source", "scan_time_ist", "symbol", "sector", "industry", *columns])
    for index, scan in enumerate(board["scans"]):
        for stock in (*board["stocks"], *board["benchmarks"]):
            if stock["pres"][index]:
                writer.writerow([board["date"], scan["source"], scan["time"], stock["sym"], stock["sector"],
                                 stock["industry"], *(stock["m"][key][index] if key in stock["m"] else None
                                                     for key in columns)])
    return output.getvalue().encode("utf-8-sig")


def setup(db, now, pipeline_status):
    glossary = read_reference("setup_glossary.json")
    folders = [entry["folder"] for entry in glossary["nse_files"]]
    sources = {source.folder: source for source in download.SOURCES}
    holidays = download.logged_holidays()
    status = []
    day = now.date()
    while len(status) < 12:
        if day.weekday() < 5:
            files = {folder: ("got" if download.have(download.target_for(sources[folder], day)) else "missing")
                     if folder in sources else "manual" for folder in folders}
            status.append({"date": day, "weekday": day.strftime("%a"), "holiday": day in holidays, "files": files})
        day -= timedelta(days=1)
    strategy_file = nse_settings.path("strategy_config")
    capital = json.loads(strategy_file.read_text(encoding="utf-8"))["sizing"].get("capital_rupees")
    return {"glossary": glossary, "folders": folders, "status": status, "pipeline": pipeline_status,
            "capital": capital, "strategy_config": str(strategy_file), "inbox": str(nse_settings.path("inbox")),
            "snapshot_as_of": pipeline.read_snapshot("strategy_latest.json").get("as_of"),
            "received": received(db, now)}


def received(db, now, days=15):
    """What Zerodha sent, one row per session of the last `days` calendar days: one-minute rows saved from the live
    feed and from Kite history, the instruments they cover, how many carry open interest, and the latest save."""
    since = history.session_time(now.date() - timedelta(days=days), time.min)
    def ist(moment):
        return moment.astimezone(history.IST).isoformat(timespec="minutes") if moment else None
    return [dict(zip(("day", "live", "history", "instruments", "with_oi", "last_saved"), (*row[:5], ist(row[5])))) for row in db.execute("""
        SELECT CAST(timezone('Asia/Kolkata', bar_start) AS DATE) AS day,
               count(*) FILTER (WHERE source = 'kite_websocket'), count(*) FILTER (WHERE source = 'kite_historical'),
               count(DISTINCT instrument_id), count(open_interest), max(last_observed_at)
        FROM market.bars_1m WHERE bar_start >= ? AND bar_start < ?
        GROUP BY 1 ORDER BY 1 DESC
    """, [since, now]).fetchall() if history.regular_day(row[0])]
