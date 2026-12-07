"""Run the existing Kite collector with minute backfill and a local chart."""
import argparse
from datetime import datetime, time, timedelta
import json
from pathlib import Path
import sys
from threading import Event, Thread
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import requests
from market_pulse import market_calendar, perf
from market_pulse.connectors.kite import collector, history
from market_pulse.nse import pipeline
from market_pulse.storage import backup
from market_pulse.web.server import serve


def write_status(stage, **details):
    path = ROOT / "runtime" / "history_status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"stage": stage, "updated_ist": datetime.now(history.IST).isoformat(), **details}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def cutoff(now):
    current = now.replace(second=0, microsecond=0) - timedelta(minutes=2)
    trade_date = current.date()
    if current.time() < history.OPEN or not history.regular_day(trade_date):
        trade_date -= history.DAY
        while not history.regular_day(trade_date):
            trade_date -= history.DAY
        return history.session_time(trade_date, history.regular_close(trade_date, futures=True))
    return min(current, history.session_time(trade_date, history.regular_close(trade_date, futures=True)))


def history_loop(root_db, headers, jobs, stop, final, once):
    try:
        with root_db.cursor() as db, requests.Session() as session:
            session.headers.update(headers)
            client = history.HistoryClient(session, stop)
            covered = history.Coverage(db)  # read from the ledger once, then kept current in memory
            last_cutoff = None
            while not stop.is_set():
                ending = final.is_set()
                target = cutoff(datetime.now(history.IST))
                if target != last_cutoff or ending:
                    write_status("backfilling", instruments=len(jobs), through_ist=target.isoformat())
                    rows, failed = history.backfill(db, client, jobs, target, covered)
                    write_status("request_errors" if failed else "pass_finished",
                                 instruments=len(jobs), rows_received=rows, failed_requests=failed,
                                 through_ist=target.isoformat())
                    print(f"Kite minute history through {target:%d %b %H:%M} IST | "
                          f"{rows:,} rows received | {failed} failed requests", flush=True)
                    last_cutoff = target if not failed else None
                    if once or ending:
                        return
                final.wait(30)
    except history.Stopping:
        write_status("stopped")
    except history.AuthenticationError as exc:
        write_status("authentication_error", error=str(exc))
        print(str(exc), flush=True)
    except Exception as exc:
        write_status("error", error=type(exc).__name__)
        print("Minute backfill stopped (" + type(exc).__name__ + ").", flush=True)


def backup_after_close(db, nightly=None):
    """Take the day's recovery copy once the regular session has closed."""
    now = datetime.now(history.IST)
    day = now.date()
    if not history.regular_day(day) or now < history.session_time(day, history.regular_close(day, futures=True)):
        return
    try:
        backup.nightly_backup(db, day, lock=nightly.lock if nightly else None,
                              busy=(lambda: nightly.worker is not None) if nightly else (lambda: False))
    except Exception as exc:
        print("Nightly backup failed (" + type(exc).__name__ + "). Collected data is unchanged.", flush=True)


class LiveConnection:
    """Keep the legacy collector's final checkpoint for process-wide shutdown."""

    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, statement, *args):
        if statement != "CHECKPOINT":
            return self.cursor.execute(statement, *args)
        return None


def prepare_kite(db, day, symbols):
    write_status("waiting_for_sign_in")
    with requests.Session() as session:
        session.headers["X-Kite-Version"] = "3"
        key, token = collector.login.sign_in(session)
        selected, jobs, mapping, missing = history.resolve(session, day, symbols)
        headers = dict(session.headers)
    collector.save_instruments(db, selected)
    history.init_tables(db, mapping)
    print(f"Resolved {len(jobs)} history instruments and {len(selected)} live subscriptions.", flush=True)
    for entry in missing:
        print(entry, flush=True)
    return key, token, selected, jobs, missing, headers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--until", type=time.fromisoformat, default=time(16, 0), help="Live stop time in IST")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history-only", action="store_true", help="Run one authenticated history pass")
    mode.add_argument("--offline", action="store_true", help="Serve the local chart from stored data")
    parser.add_argument("--symbols", nargs="+", help="Limit to the named underlyings for a pilot")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    now = datetime.now(history.IST)
    if args.until.tzinfo:
        parser.error("Give --until as an IST clock time without an offset.")
    until = history.session_time(now.date(), args.until)
    live = not (args.history_only or args.offline)
    if live and until <= now:
        parser.error("Today's live stop time has passed. Use --history-only for authenticated backfill.")
    if live and (ROOT / "runtime" / "stop_collection").exists():
        parser.error("The collector stop file is present. Clear it when collection should resume.")
    stop, final = Event(), Event()
    for warning in market_calendar.warnings(now.date()):
        print(warning, flush=True)
    with collector.create_database() as db:
        history.init_tables(db, [])
        if not args.history_only:
            pipeline.init(db)
        if args.history_only:
            _, _, _, jobs, _, headers = prepare_kite(db, now.date(), args.symbols or ())
            history_loop(db, headers, jobs, stop, final, once=True)
            backup_after_close(db)
            stage = json.loads((ROOT / "runtime/history_status.json").read_text(encoding="utf-8"))["stage"]
            return 0 if stage == "pass_finished" else 1
        with serve(db, args.port) as server:
            chart = Thread(target=server.serve_forever, name="local-chart")
            chart.start()
            address = f"http://127.0.0.1:{server.server_port}/"
            print("Market Pulse dashboard " + address, flush=True)
            print(f"Build {perf.BUILD} | process {perf.IDENTITY['pid']} | timings in runtime/performance", flush=True)
            if not args.no_browser:
                webbrowser.open(address)
            worker = None
            try:
                if live:
                    while True:
                        try:
                            key, token, selected, jobs, missing, headers = prepare_kite(db, now.date(), args.symbols or ())
                            break
                        except (collector.login.CheckError, history.HistoryError) as exc:
                            write_status("sign_in_failed", error=str(exc))
                            print(str(exc), flush=True)
                            input("Press Enter to retry Kite sign-in. The dashboard remains open. ")
                    worker = Thread(target=history_loop, name="kite-history",
                                    args=(db, headers, jobs, stop, final, False))
                    worker.start()
                    with db.cursor() as live_db:
                        collector.collect(key, token, selected, missing, LiveConnection(live_db), until)
                    if datetime.now(history.IST) >= until:
                        final.set()
                    else:
                        stop.set()
                        final.set()
                    worker.join()
                    backup_after_close(db, server.nightly)
                    print("Live collection ended. The chart remains open. Press Ctrl+C to close it.", flush=True)
                Event().wait()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                final.set()
                if worker:
                    worker.join()
                server.shutdown()
                chart.join()
        db.execute("CHECKPOINT")
        if live:
            backup_after_close(db)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as exc:
        safe = str(exc) if isinstance(exc, (collector.login.CheckError, history.HistoryError)) else type(exc).__name__
        print("Market Pulse stopped (" + safe + ").", flush=True)
        raise SystemExit(1) from None
