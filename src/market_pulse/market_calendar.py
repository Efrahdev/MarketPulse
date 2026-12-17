"""NSE trading holidays and regular closing times, read from config/market_calendar.json."""
from datetime import date, time
from functools import lru_cache
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "market_calendar.json"


def _load(path=CONFIG):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    years = {int(year): entry for year, entry in data["years"].items()}
    holidays = frozenset(date.fromisoformat(day) for entry in years.values() for day in entry["holidays"])
    eras = sorted(((date.fromisoformat(era["from"]), time.fromisoformat(era["cash"]),
                    time.fromisoformat(era["futures"]), time.fromisoformat(era["index_futures_on_expiry"]))
                   for era in data["closing_times"]), reverse=True)
    busy = data.get("busy_hours", {})
    hours = {key: time.fromisoformat(busy.get(key, default)) for key, default in
             (("heavy_work_from", "09:00"), ("heavy_work_until", "15:45"),
              ("keep_awake_from", "09:00"), ("keep_awake_until", "16:00"))}
    return years, holidays, tuple(eras), hours


YEARS, HOLIDAYS, ERAS, BUSY_HOURS = _load()


def is_holiday(day):
    return day in HOLIDAYS


def trading_day(day):
    """A weekday that is not an NSE holiday."""
    return day.weekday() < 5 and day not in HOLIDAYS


def _within(now, start, end):
    """`now` (an IST datetime) is on a trading day, at or after `start` and before `end`."""
    return trading_day(now.date()) and BUSY_HOURS[start] <= now.time().replace(tzinfo=None) < BUSY_HOURS[end]


def heavy_work_paused(now):
    """Market hours for heavy background work (config busy_hours): multi-day Kite history, the nightly NSE run
    and the day store warm-up wait; the live session needs the laptop (17 Dec 2026)."""
    return _within(now, "heavy_work_from", "heavy_work_until")


def heavy_work_resumes(now):
    """The IST datetime heavy work may start again on `now`'s day (heavy_work_until)."""
    return now.replace(hour=BUSY_HOURS["heavy_work_until"].hour, minute=BUSY_HOURS["heavy_work_until"].minute,
                       second=0, microsecond=0)


def keep_awake_hours(now):
    """Hours in which the session asks Windows not to sleep (config busy_hours)."""
    return _within(now, "keep_awake_from", "keep_awake_until")


@lru_cache(maxsize=4096)
def closing_time(day, futures=False, index_expiry=False):
    """Regular close for cash, stock or index futures on that day."""
    for start, cash, stock_futures, index_futures in ERAS:
        if day >= start:
            if not futures:
                return cash
            return index_futures if index_expiry else stock_futures
    raise ValueError(f"No closing time configured for {day}.")


def warnings(today):
    """Plain messages when the holiday list for this year or next is missing or provisional."""
    messages = []
    for year in (today.year, today.year + 1):
        if year == today.year + 1 and today.month < 12:
            continue
        status = YEARS.get(year, {}).get("status")
        if status != "official":
            state = "provisional" if status else "missing"
            messages.append(f"The {year} NSE holiday list in config/market_calendar.json is {state}. "
                            "Add the NSE circular so sessions and expiries stay correct.")
    return messages
