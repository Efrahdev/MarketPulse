"""Data completeness and freshness, measured from the database itself (not from what processes report).

Runs on demand from the Control Centre (Data Integrity) and at most every 10 minutes while the Control
Centre is open, on its own cursor, at the lowest priority (admission.py "warm": it pauses while the
collector writes or a person's request is being computed). Reads only; changes nothing.

Checks
  minutes      one-minute candles stored for the last finished session (and today so far), per
               instrument, against the regular-session minutes from config/market_calendar.json
  history      Kite minute history coverage per active instrument (market.history_state) against the
               newest minute it should cover now, and requests whose last attempt failed
  nse          newest NSE end-of-day day imported (cash, F&O, delivery) against the newest day NSE has
               published by now; the strategy's as-of day
  backup       newest verified nightly copy of the database (data/backups)
  calendar     next year's NSE holiday list still provisional
  stop flag    runtime/stop_collection present (blocks console live collection)
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from threading import Lock, Thread
from time import monotonic, perf_counter

from market_pulse import market_calendar
from market_pulse.admission import ADMISSION

from . import clock as market
from .instance import IST, ROOT, STOP_FLAG

RANK = {"ok": 0, "na": 0, "unknown": 1, "warn": 2, "error": 3}
AUTO_EVERY = 600


def worst(states):
    return max(states, key=lambda s: RANK.get(s, 1), default="unknown")


def history_target(now):
    """The newest minute Kite history should have covered by now (window end, like session.cutoff), and
    the slack allowed while the market is open (a full pass takes about 6 minutes)."""
    clock = market.market_clock(now)
    if clock["open"]:
        target = now.astimezone(IST).replace(second=0, microsecond=0) - timedelta(minutes=2)
        opened = datetime.fromisoformat(clock["open_ist"])
        return max(target, opened), timedelta(minutes=12)
    day = date.fromisoformat(clock["last_finished_session"])
    return market.at(day, market_calendar.closing_time(day, futures=True)), timedelta(0)


def trading_days_between(older, newer):
    """Trading days after `older` up to and including `newer`."""
    count, day = 0, older
    while day < newer:
        day += timedelta(days=1)
        count += market.trading_day(day)
    return count


def check_minutes(conn, day, now, active):
    """Stored minutes per active instrument on `day` (both sources count; the source rule picks one)."""
    start = market.at(day, market.OPEN)
    end = market.at(day, market_calendar.closing_time(day, futures=True))
    ADMISSION.pause("warm")
    rows = conn.execute("""
        SELECT instrument_id, count(DISTINCT bar_start) FROM market.bars_1m
        WHERE bar_start >= ? AND bar_start < ? GROUP BY ALL""", [start, end]).fetchall()
    stored = dict(rows)
    result = {"_stored": stored}
    for kind, futures in (("cash and index", False), ("futures", True)):
        names = [name for name, is_future in active.items() if is_future == futures]
        expected = market.minutes_elapsed(now, day, futures=futures)
        if not names or not expected:
            continue
        complete = sum(stored.get(name, 0) >= expected - 1 for name in names)
        empty = [name for name in names if not stored.get(name)]
        short = sorted((name for name in names if 0 < stored.get(name, 0) < expected - 1),
                       key=lambda name: stored.get(name, 0))
        result[kind] = {"instruments": len(names), "expected_minutes": expected, "complete": complete,
                        "empty": len(empty), "partial": len(short),
                        "examples": [f"{name}: {stored.get(name, 0)} of {expected}" for name in short[:5]]
                        + [f"{name}: none" for name in empty[:5]]}
    return result


def minutes_state(summary, futures_lenient=True):
    states, lines = [], []
    for kind, item in summary.items():
        if kind.startswith("_"):
            continue
        missing = item["instruments"] - item["complete"]
        share = missing / item["instruments"]
        if kind == "futures" and futures_lenient:
            state = "ok" if share <= 0.10 else "warn"
        else:
            state = "ok" if missing <= 1 else "warn" if share <= 0.05 else "error"
        states.append(state)
        lines.append(f"{kind}: {item['complete']} of {item['instruments']} complete "
                     f"({item['expected_minutes']} minutes each)"
                     + (f", {item['partial']} partial, {item['empty']} empty" if missing else ""))
    return worst(states) if states else "na", lines


def run_checks(conn, now=None):
    now = (now or datetime.now(IST)).astimezone(IST)
    started = perf_counter()
    clock = market.market_clock(now)
    checks, result = [], {"ran_at": now.isoformat(timespec="seconds")}
    today = now.date()
    ADMISSION.pause("warm")
    active = {name: kind == "FUT" for name, kind in conn.execute(
        "SELECT instrument_id, instrument_type FROM market.instruments WHERE expiry IS NULL OR expiry >= ?",
        [today]).fetchall()}

    # 1. minutes of the last finished session, and today so far
    finished = date.fromisoformat(clock["last_finished_session"])
    summary = check_minutes(conn, finished, now, active) if active else {}
    state, lines = minutes_state(summary)
    if not active:
        state, lines = "warn", ["No active instruments saved yet (sign in to Kite once to load them)."]
    checks.append({"id": "minutes_last_session", "title": f"Minutes stored for {finished:%a %d %b}",
                   "state": state, "summary": lines[0] if lines else "No session to check",
                   "details": lines[1:] + [example for kind, item in summary.items() if not kind.startswith("_")
                                           for example in item["examples"]]})
    today_summary = {}
    if clock["open"] or (clock["trading_day"] and clock["phase"] == "closed" and finished != today):
        today_summary = check_minutes(conn, today, now, active)
        state, lines = minutes_state(today_summary)
        checks.append({"id": "minutes_today", "title": "Minutes stored today so far", "state": state,
                       "summary": lines[0] if lines else "Nothing expected yet",
                       "details": lines[1:] + [e for kind, item in today_summary.items() if not kind.startswith("_")
                                                      for e in item["examples"]]})

    # 2. Kite minute history coverage
    target, slack = history_target(now)
    ADMISSION.pause("warm")
    rows = conn.execute("""
        SELECT i.instrument_id, s.covered_through, s.last_error
        FROM market.instruments i LEFT JOIN market.history_state s USING (instrument_id)
        WHERE i.expiry IS NULL OR i.expiry >= ?""", [today]).fetchall()
    # Instrument by instrument: minutes stored against minutes expected, and Kite history coverage.
    stored_last, stored_today = summary.get("_stored", {}), today_summary.get("_stored")
    table = []
    for name, through, error in rows:
        futures = active.get(name, False)
        expected_last = market.minutes_elapsed(now, finished, futures=futures)
        entry = {"instrument": name, "kind": "futures" if futures else "cash/index",
                 "last_session": stored_last.get(name, 0), "last_expected": expected_last,
                 "history_through": through.astimezone(IST).isoformat(timespec="minutes") if through else None,
                 "history_ok": through is not None and through >= target - slack, "error": error}
        if stored_today is not None:
            entry["today"] = stored_today.get(name, 0)
            entry["today_expected"] = market.minutes_elapsed(now, today, futures=futures)
        entry["complete"] = (entry["last_session"] >= expected_last - 1
                             and (stored_today is None or entry["today"] >= entry["today_expected"] - 1)
                             and entry["history_ok"] and not error)
        table.append(entry)
    result["instruments"] = sorted(table, key=lambda item: (item["complete"], item["instrument"]))
    result["session_checked"] = finished.isoformat()
    behind = [(name, through) for name, through, _ in rows if through is None or through < target - slack]
    failing = [(name, error) for name, _, error in rows if error]
    oldest = min((through for _, through in behind if through is not None), default=None)
    result["history"] = {"instruments": len(rows), "behind": len(behind), "failing": len(failing),
                         "target_ist": target.isoformat(timespec="minutes"),
                         "oldest_covered_ist": oldest.astimezone(IST).isoformat(timespec="minutes") if oldest else None}
    state = "ok" if not behind and not failing else "warn" if len(behind) <= max(5, len(rows) // 20) else "error"
    details = [f"{name}: covered through {through.astimezone(IST):%d %b %H:%M}" if through else f"{name}: never"
               for name, through in sorted(behind, key=lambda item: item[1] or datetime.min.replace(tzinfo=IST))[:8]]
    details += [f"{name}: last request failed ({error})" for name, error in failing[:5]]
    checks.append({"id": "history", "title": "Kite minute history coverage", "state": state if rows else "warn",
                   "summary": ("No active instruments recorded yet (sign in to Kite once)" if not rows else
                               f"All {len(rows)} active instruments covered through {target:%d %b %H:%M}"
                               if rows and not behind and not failing else
                               f"{len(behind)} of {len(rows)} instruments behind {target:%d %b %H:%M}"
                               + (f", {len(failing)} with a failed last request" if failing else "")),
                   "details": details})

    # 3. NSE end-of-day files imported
    latest = {}
    for source, sql in (("cash", "SELECT max(trad_dt) FROM raw.cash_bhavcopy_1d"),
                        ("F&O", "SELECT max(trad_dt) FROM raw.fo_bhavcopy_1d"),
                        ("delivery", "SELECT max(date1) FROM raw.delivery_1d")):
        ADMISSION.pause("warm")
        try:
            latest[source] = conn.execute(sql).fetchone()[0]
        except Exception:
            latest[source] = None
    expected = date.fromisoformat(clock["nse_expected_day"])
    days = [day for day in latest.values() if day]
    newest_common = min(days) if len(days) == len(latest) else None
    behind_days = trading_days_between(newest_common, expected) if newest_common else None
    strategy = _strategy_as_of()
    result["nse"] = {"latest_day": newest_common.isoformat() if newest_common else None,
                     "per_report": {k: v.isoformat() if v else None for k, v in latest.items()},
                     "trading_days_behind": behind_days, "strategy_as_of": strategy}
    if newest_common is None:
        state, text = "error", "Some NSE reports have never been imported"
    elif behind_days == 0:
        state, text = "ok", f"Imported through {newest_common:%a %d %b} (cash, F&O and delivery)"
    else:
        state = "warn" if behind_days == 1 else "error"
        text = f"Imported through {newest_common:%a %d %b}; NSE has published up to {expected:%a %d %b}"
    detail = [f"{k}: {v:%d %b}" if v else f"{k}: none" for k, v in latest.items()]
    if strategy:
        detail.append(f"Strategy as of {strategy}")
    if clock["nse_today_pending"]:
        detail.append("Today's files are usually published between 19:30 and 21:30 IST.")
    checks.append({"id": "nse", "title": "NSE end-of-day reports", "state": state, "summary": text, "details": detail})

    # 4. nightly database backup
    checks.append(_backup_check(date.fromisoformat(clock["last_finished_session"])))

    # 5. calendar and stop flag
    if clock["warnings"]:
        checks.append({"id": "calendar", "title": "Holiday calendar", "state": "warn",
                       "summary": clock["warnings"][0], "details": clock["warnings"][1:]})
    else:
        checks.append({"id": "calendar", "title": "Holiday calendar", "state": "ok",
                       "summary": "Holiday lists are official for this year (and next, from December)", "details": []})
    if STOP_FLAG.exists():
        checks.append({"id": "stop_flag", "title": "Stop flag", "state": "warn",
                       "summary": "runtime\\stop_collection is present: console live collection will refuse to start",
                       "details": ["Start (collector) or START ALL clears it, because pressing Start means resume."]})
    result["checks"] = checks
    result["state"] = worst(check["state"] for check in checks)
    result["seconds"] = round(perf_counter() - started, 2)
    return result


def _strategy_as_of():
    try:
        value = json.loads((ROOT / "runtime/nse/strategy_latest.json").read_text(encoding="utf-8")).get("as_of")
        return str(value)[:10] if value else None
    except (OSError, ValueError):
        return None


def _backup_check(finished):
    from market_pulse.storage import backup
    try:
        config = backup.settings()
    except Exception:
        config = {"enabled": True, "folder": ROOT / "data/backups"}
    folder = Path(config["folder"])
    copies = sorted(folder.glob(backup.PREFIX + "*.duckdb")) if folder.exists() else []
    if not config.get("enabled", True):
        return {"id": "backup", "title": "Nightly database backup", "state": "warn",
                "summary": "Nightly backup is switched off in config/storage_policy.json", "details": []}
    if not copies:
        return {"id": "backup", "title": "Nightly database backup", "state": "warn",
                "summary": f"No backup found in {folder}",
                "details": ["A verified copy is made after live collection ends, or when the app stops after market hours."]}
    newest = copies[-1]
    try:
        day = datetime.strptime(newest.stem[len(backup.PREFIX):], "%Y%m%d").date()
    except ValueError:
        day = None
    gap = trading_days_between(day, finished) if day else None
    state = "ok" if gap == 0 else "warn" if gap is not None and gap <= 1 else "error"
    return {"id": "backup", "title": "Nightly database backup", "state": state,
            "summary": f"Newest verified copy: {day:%a %d %b}" if day else f"Newest copy: {newest.name}",
            "details": [f"{copy.name} ({copy.stat().st_size / 1e9:.2f} GB)" for copy in copies[-2:]]}


class IntegrityRunner:
    """Runs the checks on a worker thread; the Control Centre reads the last result from memory."""

    def __init__(self, db):
        self.db = db
        self.lock = Lock()
        self.result = None
        self.thread = None
        self.error = None
        self.attempted = None  # monotonic time of the last start

    def start(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return False
            self.attempted = monotonic()
            self.thread = Thread(target=self._run, name="integrity-check", daemon=True)
            self.thread.start()
            return True

    def running(self):
        with self.lock:
            return self.thread is not None and self.thread.is_alive()

    def _run(self):
        try:
            with ADMISSION.background("warm", mark=False), self.db.cursor() as conn:
                conn.execute("SET TimeZone='Asia/Kolkata'")
                result = run_checks(conn)
            with self.lock:
                self.result, self.error = result, None
        except Exception as exc:
            with self.lock:
                self.error = f"Integrity check failed ({type(exc).__name__}: {str(exc)[:160]})"

    def latest(self, auto=True):
        """The newest result; starts a fresh run in the background when it is older than AUTO_EVERY."""
        with self.lock:
            result, error, attempted = self.result, self.error, self.attempted
        if auto and (attempted is None or monotonic() - attempted > AUTO_EVERY):
            self.start()
        return {"result": result, "running": self.running(), "error": error}
