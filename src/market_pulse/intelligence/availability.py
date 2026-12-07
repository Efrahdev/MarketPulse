"""Point in time: when each observation could be known, and therefore used.

Two times are kept for every source and session: when this app first loaded it (`first_observed_at`,
from meta.file_load) and when a decision may use it (`available_at`, from the rule below). Past NSE
publication times are unknown, so the documented conservative rule is used for every session:

    NSE end-of-day reports of session D (cash bhavcopy, delivery, F&O bhavcopy, index closes)
        -> usable from the open (09:15 IST) of the next regular session.
    Kite one-minute candle starting at t -> usable from t + 1 minute (provisional until Kite history
        replaces the WebSocket minute; the source rule in connectors/kite/history.py).
    FPI fortnightly report for a period ending P -> usable from its publication date + 1 day, or
        P + 15 days when the file does not say when it was published.

Consequences enforced in panel.py: a daily snapshot of session D is decided at the next open (it may use
D's delivery); an intraday snapshot during D uses only end-of-day data of sessions before D, so today's
delivery can never feed today's 11:30 reading.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from market_pulse import market_calendar

IST = ZoneInfo("Asia/Kolkata")
OPEN = time(9, 15)
EOD_SOURCES = ("cash_bhavcopy", "delivery", "fo_bhavcopy", "index_close")
RULES = {
    "eod": "NSE end-of-day reports of a session are used from the next regular session's 09:15 IST open",
    "minute": "A Kite one-minute candle is used from one minute after it starts; provisional until Kite history",
    "fpi": "An FPI fortnightly report is used from the day after it is published (period end + 15 days if unknown)",
}


def regular_day(day: date) -> bool:
    return day.weekday() < 5 and not market_calendar.is_holiday(day)


def next_session(day: date) -> date:
    day += timedelta(days=1)
    while not regular_day(day):
        day += timedelta(days=1)
    return day


def previous_session(day: date) -> date:
    day -= timedelta(days=1)
    while not regular_day(day):
        day -= timedelta(days=1)
    return day


def at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, IST)


def eod_available_at(session: date) -> datetime:
    """When the end-of-day reports of `session` may be used (the conservative rule)."""
    return at(next_session(session), OPEN)


def daily_decision_time(session: date) -> datetime:
    """A daily snapshot of `session` is for decisions at the next open."""
    return eod_available_at(session)


def minute_available_at(bar_start: datetime) -> datetime:
    return bar_start + timedelta(minutes=1)


def fpi_available_at(period_end: date, published_on: date | None) -> datetime:
    if published_on is not None:
        return at(published_on + timedelta(days=1), time(0, 0))
    return at(period_end + timedelta(days=15), time(0, 0))


def usable_eod_sessions(sessions, decision_time: datetime):
    """The sessions whose end-of-day reports may be used at `decision_time`."""
    return [s for s in sessions if eod_available_at(s) <= decision_time]


def sync(conn):
    """Record first-observed and available times of every NSE end-of-day session already loaded."""
    has_log = bool(conn.execute("""SELECT count(*) FROM information_schema.tables
                                   WHERE table_schema='meta' AND table_name='file_load'""").fetchone()[0])
    if not has_log:
        return 0
    rows = conn.execute("""
        SELECT source, data_date, min(loaded_at) FROM meta.file_load
        WHERE status IN ('loaded', 'replaced') AND data_date IS NOT NULL
          AND source IN (SELECT unnest(?::VARCHAR[]))
        GROUP BY source, data_date""", [list(EOD_SOURCES)]).fetchall()
    items = []
    for source, day, loaded in rows:
        observed = None
        if loaded is not None:  # meta.file_load stores local (IST) wall-clock time without a zone
            observed = loaded.replace(tzinfo=IST) if loaded.tzinfo is None else loaded
        items.append((source, day, observed, eod_available_at(day), RULES["eod"]))
    if items:
        cols = [list(c) for c in zip(*items)]
        conn.execute("""INSERT OR REPLACE INTO intel.source_availability
            SELECT unnest(?::VARCHAR[]), unnest(?::DATE[]), unnest(?::TIMESTAMPTZ[]), unnest(?::TIMESTAMPTZ[]),
                   unnest(?::VARCHAR[])""", cols)
    return len(rows)


def utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)
