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
    return years, holidays, tuple(eras)


YEARS, HOLIDAYS, ERAS = _load()


def is_holiday(day):
    return day in HOLIDAYS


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
