"""Read-only start-up check: how much one-minute data is already stored, and how far behind it is.

It changes nothing. The Kite backfill inside start_session.cmd does the real catch-up
after sign-in; this check only tells you what to expect. It never stops the launcher.
"""
import json
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "database" / "market_pulse.duckdb"
STATUS = ROOT / "runtime" / "history_status.json"
IST = timezone(timedelta(hours=5, minutes=30))
OPEN, CLOSE = time(9, 15), time(15, 30)   # approximate; the real calendar is in config/market_calendar.json


def say(text=""):
    print(text, flush=True)


def main():
    now = datetime.now(IST)
    say("---- History due-diligence check ----")
    say(f"Time now (IST): {now:%a %d %b %Y %H:%M}")
    if not DB.exists():
        say("No database yet. This looks like a first run, so the app will build history after Kite sign-in.")
        return
    try:
        import duckdb
        db = duckdb.connect(str(DB), read_only=True)
    except Exception as exc:
        say(f"Could not open the database read-only ({type(exc).__name__}). Another Market Pulse window may be using it.")
        return
    try:
        db.execute("SET TimeZone='Asia/Kolkata'")
        tables = {r[0] for r in db.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='market'").fetchall()}
        if "bars_1m" not in tables:
            say("No one-minute table yet. History will be built after Kite sign-in.")
            return
        total, instruments, first, last = db.execute(
            "SELECT count(*), count(DISTINCT instrument_id), min(bar_start), max(bar_start) FROM market.bars_1m").fetchone()
        if not total:
            say("The one-minute table is empty. History will be built after Kite sign-in.")
            return
        say(f"Stored: {total:,} one-minute bars for {instruments} instruments.")
        say(f"Oldest bar: {first.astimezone(IST):%d %b %Y %H:%M}   Newest bar: {last.astimezone(IST):%d %b %Y %H:%M}")
        behind = now - last.astimezone(IST)
        today = now.date()
        start = datetime.combine(today, OPEN, IST)
        end = min(now, datetime.combine(today, CLOSE, IST))
        if today.weekday() < 5 and now > start:
            expected = int((end - start).total_seconds() // 60)
            have = db.execute(
                "SELECT coalesce(max(n),0) FROM (SELECT count(DISTINCT bar_start) n FROM market.bars_1m "
                "WHERE bar_start >= ? AND bar_start < ? GROUP BY instrument_id)", [start, end]).fetchone()[0]
            say(f"Today so far: about {expected} session minutes have passed; the best-covered instrument has {have}.")
            if have < expected - 2:
                say(f"  -> About {expected - have} minutes are missing today. Kite backfill will fill them after sign-in.")
            else:
                say("  -> Today looks fully covered so far.")
        elif behind > timedelta(hours=1):
            say(f"Newest stored bar is {behind.days} day(s) {behind.seconds // 3600} hour(s) old. Backfill will catch up after sign-in.")
        if "history_gaps" in tables:
            gaps = db.execute("SELECT count(*), count(DISTINCT instrument_id) FROM market.history_gaps").fetchone()
            say(f"Recorded gaps from earlier backfills: {gaps[0]:,} across {gaps[1]} instruments.")
        if STATUS.exists():
            s = json.loads(STATUS.read_text(encoding="utf-8"))
            say(f"Last backfill status: {s.get('stage')} (updated {s.get('updated_ist', 'unknown')}, failed requests: {s.get('failed_requests', 'n/a')})")
        if now.time() >= time(16, 0):
            say("Note: it is after 16:00 IST, so live collection will refuse to start. Use --history-only for a backfill.")
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"History check skipped ({type(exc).__name__}). Starting anyway.", flush=True)
    sys.exit(0)
