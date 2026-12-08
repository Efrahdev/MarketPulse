"""The NSE trading clock: is the market open now, which session is the last finished one, and which day's
NSE end-of-day files should already be published. Holidays and closing times come from
config/market_calendar.json (market_calendar.py); nothing here is hard-coded per year."""
from datetime import datetime, time, timedelta

from market_pulse import market_calendar

from .instance import IST

PRE_OPEN, OPEN = time(9, 0), time(9, 15)
COLLECT_UNTIL = time(16, 0)          # the collector's default scheduled stop (session.py --until)
NSE_FIRST, NSE_DUE = time(19, 30), time(21, 30)  # NSE evening passes (config/nse_pipeline.json): first, last


def trading_day(day):
    return day.weekday() < 5 and not market_calendar.is_holiday(day)


def previous_trading_day(day):
    day -= timedelta(days=1)
    while not trading_day(day):
        day -= timedelta(days=1)
    return day


def at(day, clock):
    return datetime.combine(day, clock, IST)


def market_clock(now=None):
    """Plain facts about the market at `now` (IST)."""
    now = (now or datetime.now(IST)).astimezone(IST)
    day = now.date()
    trading = trading_day(day)
    cash_close = market_calendar.closing_time(day)
    futures_close = market_calendar.closing_time(day, futures=True)
    if not trading:
        phase = "weekend" if day.weekday() >= 5 else "holiday"
    elif now < at(day, PRE_OPEN):
        phase = "before_open"
    elif now < at(day, OPEN):
        phase = "pre_open"
    elif now < at(day, futures_close):
        phase = "open"
    else:
        phase = "closed"
    finished = day if trading and phase == "closed" else previous_trading_day(day)
    if trading and now >= at(day, NSE_DUE):
        nse_due = day
    else:
        nse_due = previous_trading_day(day)
    nse_waiting = trading and at(day, NSE_FIRST) <= now < at(day, NSE_DUE) or (trading and phase == "closed"
                                                                                and now < at(day, NSE_FIRST))
    return {
        "now_ist": now.isoformat(timespec="seconds"),
        "trading_day": trading,
        "phase": phase,                       # weekend | holiday | before_open | pre_open | open | closed
        "open": phase == "open",
        "open_ist": at(day, OPEN).isoformat(timespec="minutes") if trading else None,
        "cash_close_ist": at(day, cash_close).isoformat(timespec="minutes") if trading else None,
        "futures_close_ist": at(day, futures_close).isoformat(timespec="minutes") if trading else None,
        "collect_until_ist": at(day, COLLECT_UNTIL).isoformat(timespec="minutes") if trading else None,
        "collect_possible": trading and now < at(day, COLLECT_UNTIL),
        "last_finished_session": finished.isoformat(),
        "nse_expected_day": nse_due.isoformat(),        # the newest day whose NSE files should be out now
        "nse_today_pending": bool(nse_waiting),          # today's NSE files are due later this evening
        "warnings": market_calendar.warnings(day),
    }


def minutes_elapsed(now, day=None, futures=False):
    """Regular-session minutes that should have closed by `now` (two minutes of grace, like Kite history)."""
    now = now.astimezone(IST)
    day = day or now.date()
    if not trading_day(day):
        return 0
    start = at(day, OPEN)
    end = at(day, market_calendar.closing_time(day, futures=futures))
    cutoff = min(end, now.replace(second=0, microsecond=0) - timedelta(minutes=2)) if day == now.date() else end
    return max(0, int((cutoff - start).total_seconds() // 60))
