"""Run the existing Kite collector with minute backfill and a local chart.

Modes
  (default)       console: Kite sign-in typed into this window, then live collection and history
  --managed       started by the Control Centre (01 - START MARKET PULSE): no prompts; every part is
                  started and stopped from the Control Centre page (control/services.py)
  --offline       stored data only, no sign-in at start (the Control Centre can still sign in later)
  --history-only  one authenticated Kite history pass, then exit
  --lifeline      with --offline, for isolated QA only: stop gracefully when stdin closes (scripts/qa_session.py)

In every mode except --history-only the web server answers /api/control/* (the Control Centre) and a
graceful stop request closes the process cleanly: live minutes saved, history stopped between requests,
the day's backup taken when this process changed minutes after the close.
"""
import argparse
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import sys
from contextlib import contextmanager
from threading import Event, Thread
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import requests
from market_pulse import forward_log, market_calendar, perf
from market_pulse.connectors.kite import collector, history
from market_pulse.control.instance import session_lock
from market_pulse.keep_awake import KeepAwake
from market_pulse.control.services import ControlError, LiveConnection, Services  # noqa: F401  (LiveConnection kept here too)
from market_pulse.nse import pipeline
from market_pulse.storage import backup
from market_pulse.storage.db_gate import DatabaseBusy, DatabaseGate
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


def history_loop(root_db, headers, jobs, stop, final, once, rerun=None):
    """Kite minute history passes until stopped. `rerun` (Control Centre "Sync") asks for a pass now even
    when the newest minute has not moved, so recorded gaps are retried at once."""
    try:
        with root_db.cursor() as db, requests.Session() as session:
            session.headers.update(headers)
            client = history.HistoryClient(session, stop)
            covered = history.Coverage(db)  # read from the ledger once, then kept current in memory
            last_cutoff = None
            while not stop.is_set():
                ending = final.is_set()
                target = cutoff(datetime.now(history.IST))
                asked = rerun is not None and rerun.is_set()
                if target != last_cutoff or ending or asked:
                    if asked:
                        rerun.clear()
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
                for _ in range(30):  # the next check within 30 s; at once when asked, finishing or stopping
                    if final.is_set() or stop.is_set() or (rerun is not None and rerun.is_set()):
                        break
                    final.wait(1)
            write_status("stopped")
    except history.Stopping:
        write_status("stopped")
    except history.AuthenticationError as exc:
        write_status("authentication_error", error=str(exc))
        print(str(exc), flush=True)
    except Exception as exc:
        write_status("error", error=type(exc).__name__)
        print("Minute backfill stopped (" + type(exc).__name__ + ").", flush=True)


def backup_after_close(db, nightly=None):
    """Take the day's recovery copy once the regular session has closed. Returns the copy's path or None."""
    now = datetime.now(history.IST)
    day = now.date()
    if not history.regular_day(day) or now < history.session_time(day, history.regular_close(day, futures=True)):
        return None
    try:                                       # forward log first, so the day's backup holds it (tracker 23)
        forward_log.freeze_day(db, day, now)
    except Exception as exc:
        print("Forward log failed (" + type(exc).__name__ + "). The backup goes ahead.", flush=True)
    try:
        return backup.nightly_backup(db, day, lock=nightly.lock if nightly else None,
                                     busy=(lambda: nightly.worker is not None) if nightly else (lambda: False))
    except Exception as exc:
        print("Nightly backup failed (" + type(exc).__name__ + "). Collected data is unchanged.", flush=True)
        return None


def resolve_kite(db, session, day, symbols):
    """With a signed-in Kite session: resolve today's instruments, save them, prepare history tables."""
    selected, jobs, mapping, missing = history.resolve(session, day, symbols)
    headers = dict(session.headers)
    collector.save_instruments(db, selected)
    history.init_tables(db, mapping)
    print(f"Resolved {len(jobs)} history instruments and {len(selected)} live subscriptions.", flush=True)
    for entry in missing:
        print(entry, flush=True)
    return selected, jobs, mapping, missing, headers


def prepare_kite(db, day, symbols):
    """Console sign-in (API key and secret typed into this window), then resolve_kite."""
    write_status("waiting_for_sign_in")
    with requests.Session() as session:
        session.headers["X-Kite-Version"] = "3"
        key, token = collector.login.sign_in(session)
        selected, jobs, _mapping, missing, headers = resolve_kite(db, session, day, symbols)
    return key, token, selected, jobs, missing, headers


def wait_until(event, until=None):
    """Wait for `event` (or the thread `until` to end) in short steps, so Ctrl+C is noticed on Windows."""
    while not event.wait(0.5):
        if until is not None and not until.is_alive():
            return


def stop_when_stdin_closes(services, fd=None):
    """--lifeline: scripts/qa_session.py holds this process's stdin open. When that wrapper ends, however it ends
    (even killed outright), the pipe closes and this asks for the same graceful stop as Stop All.

    The pipe is read with os.read on its descriptor, never through sys.stdin's buffered reader: a daemon thread
    blocked inside that reader holds its lock, and when the session stopped another way (a POSTed shutdown while
    the wrapper still held the pipe) the interpreter's exit aborted with "Fatal Python error: _enter_buffered_busy"
    (Windows exit 3221225477, 16 Dec 2026). The stop itself had already finished cleanly."""
    fd = sys.stdin.fileno() if fd is None else fd

    def watch():
        try:
            while os.read(fd, 4096):
                pass
        except (OSError, ValueError):
            pass
        services.request_shutdown("QA wrapper ended")

    thread = Thread(target=watch, name="lifeline", daemon=True)
    thread.start()
    return thread


# Seconds the shutdown waits for every cursor to close (busy ones are interrupted) before the checkpoint.
QUIESCE_SECONDS = 20


@contextmanager
def open_database():
    """The process's database (storage/db_gate.py). On the way out every cursor is closed first (busy ones
    interrupted, within QUIESCE_SECONDS); only then is the connection closed. If a cursor is still busy at the
    deadline the connection is left open and DatabaseBusy names the threads: committed data is in the WAL."""
    db = DatabaseGate(collector.create_database())
    # Every 10 s: discard results left unread on an idle cursor (they stop DuckDB's automatic checkpoint) and put
    # the write-ahead log size in the process sample; a log over 64 MB is recorded with what holds it open.
    db.start_watch(record=perf.RECORDER.record)
    perf.RECORDER.samplers.append(lambda: {"db_" + key: value for key, value in db.state.items()})
    try:
        yield db
    finally:
        db.quiesce(QUIESCE_SECONDS)
        db.close()


def quiet_database(db):
    """Close every reader before the final checkpoint and backup; one line on what that took."""
    report = db.quiesce(QUIESCE_SECONDS)
    print(f"Database readers closed: {report['closed']} cursors in {report['seconds']} s"
          + (f", interrupted: {', '.join(report['interrupted'])}" if report["interrupted"] else "") + ".", flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--until", type=time.fromisoformat, default=time(16, 0), help="Live stop time in IST")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history-only", action="store_true", help="Run one authenticated history pass")
    mode.add_argument("--offline", action="store_true", help="Serve the local chart from stored data")
    mode.add_argument("--managed", action="store_true", help="Started by the Control Centre: no prompts")
    parser.add_argument("--symbols", nargs="+", help="Limit to the named underlyings for a pilot")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--lifeline", action="store_true",
                        help="Isolated QA only (scripts/qa_session.py): stop gracefully when stdin closes")
    args = parser.parse_args()
    if args.lifeline and not args.offline:
        parser.error("--lifeline is for isolated offline QA sessions (scripts/qa_session.py) only.")
    now = datetime.now(history.IST)
    if args.until.tzinfo:
        parser.error("Give --until as an IST clock time without an offset.")
    until = history.session_time(now.date(), args.until)
    live = not (args.history_only or args.offline or args.managed)
    if live and until <= now:
        parser.error("Today's live stop time has passed. Use --history-only for authenticated backfill.")
    if live and (ROOT / "runtime" / "stop_collection").exists():
        parser.error("The collector stop file is present. Clear it when collection should resume.")
    run_mode = "managed" if args.managed else "offline" if args.offline else "history-only" if args.history_only else "console"
    # One copy only: the OS lock is released when this process ends, however it ends.
    lock = session_lock()
    if not lock.acquire(mode=run_mode, port=args.port, build=perf.BUILD):
        info = lock.info()
        print(f"Market Pulse is already running (process {info.get('pid', '?')}, started "
              f"{info.get('since_ist', '?')}, {info.get('mode', '?')} mode). Use the Control Centre "
              "(03 - CONTROL CENTRE) or 04 - STOP MARKET PULSE first.", flush=True)
        return 3
    stop, final = Event(), Event()
    for warning in market_calendar.warnings(now.date()):
        print(warning, flush=True)
    clean = {"collection_saved": None, "backup": None}
    # Windows stays awake in market hours while this session runs (keep_awake.py); never for offline or QA sessions.
    awake = KeepAwake(enabled=not args.offline, record=perf.RECORDER.record)
    perf.RECORDER.samplers.append(lambda: {"awake_requested": awake.requested})
    with lock, awake, open_database() as db:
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
            services = Services(db, server, mode=run_mode, until=args.until, symbols=args.symbols or (),
                                history_loop=history_loop, backup_after_close=backup_after_close,
                                resolve_kite=resolve_kite)
            server.control = services  # /api/control/* (web/server.py)
            if args.lifeline:
                stop_when_stdin_closes(services)
            chart = Thread(target=server.serve_forever, name="local-chart")
            chart.start()
            lock.update(port=server.server_port, mode=run_mode, build=perf.BUILD)
            address = f"http://127.0.0.1:{server.server_port}/"
            print("Market Pulse dashboard " + address, flush=True)
            print(f"Build {perf.BUILD} | process {perf.IDENTITY['pid']} | timings in runtime/performance", flush=True)
            if not args.no_browser and not args.managed:
                webbrowser.open(address)
            try:
                if live:
                    while not services.shutdown.is_set():
                        try:
                            with db.cursor() as cursor:
                                key, token, selected, jobs, missing, headers = prepare_kite(
                                    cursor, now.date(), args.symbols or ())
                            services.adopt_console_sign_in(key, token, selected, jobs, missing, headers)
                            break
                        except (collector.login.CheckError, history.HistoryError) as exc:
                            write_status("sign_in_failed", error=str(exc))
                            print(str(exc), flush=True)
                            input("Press Enter to retry Kite sign-in. The dashboard remains open. ")
                    if not services.shutdown.is_set():
                        services.sync_history()
                        try:
                            services.start_collector()
                            wait_until(services.shutdown, services.collector_thread)
                        except ControlError as exc:
                            print(str(exc), flush=True)
                    if not services.shutdown.is_set():
                        print("Live collection ended. The chart remains open. Press Ctrl+C to close it.", flush=True)
                elif args.managed:
                    print("Started by the Control Centre: http://127.0.0.1:8767/", flush=True)
                wait_until(services.shutdown)
            except KeyboardInterrupt:
                services.note("Ctrl+C in the console window.")
            finally:
                clean["collection_saved"] = services.close() or None
                server.shutdown()
                chart.join()
        # No checkpoint or close while any thread still reads: every cursor is closed first (storage/db_gate.py).
        clean["database"] = quiet_database(db)
        db.execute("CHECKPOINT")
        if live:
            clean["backup"] = backup_after_close(db)
        else:
            clean["backup"] = services.final_backup()  # only if this process changed minutes today
    Services.write_exit(clean=True, mode=run_mode, reason=(services.stopping or {}).get("reason", "closed"), **clean)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except Exception as exc:
        safe = str(exc) if isinstance(exc, (collector.login.CheckError, history.HistoryError, DatabaseBusy)) \
            else type(exc).__name__
        print("Market Pulse stopped (" + safe + ").", flush=True)
        Services.write_exit(clean=False, error=safe)
        # A DatabaseBusy stop is reported as failed with the readers named; the process is never force-killed.
        raise SystemExit(1) from None
