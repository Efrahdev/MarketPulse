#!/usr/bin/env python3
"""Sector Pulse: local intraday dashboard for TradingView Pine Screener scans.

  python app.py                      start the dashboard (opens your browser)
  python app.py ingest FILE --time 12:15 [--date 2026-11-27] [--tf 15] [--dataset live]
  python app.py demo                 reload the demo day
  python app.py demo --remove        remove the demo day (your live scans stay)
  python app.py reset --yes          delete every scan, live and demo, and start empty
  python app.py reprocess            re-read every stored paste with the current metrics.json
  python app.py reload-map           re-read the sector map and overrides
  python app.py days                 list stored days

Needs Python 3.9 or newer. No packages to install.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("Sector Pulse needs Python 3.9 or newer.")

from sdash import analytics, db, ingest
from sdash.util import now_ist


def open_db(path: str | None):
    cfg = db.load_config()
    db_path = Path(path) if path else db.ROOT / "data" / "sector_pulse.db"
    conn = db.connect(db_path)
    db.init_db(conn)
    db.sync_registry(conn)
    db.load_reference(conn, cfg)
    n = ingest.migrate_metrics(conn, cfg)
    if n:
        print(f"  Re-read {n} stored scans for the updated metric registry.")
    return conn, cfg, db_path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sector Pulse")
    ap.add_argument("--db", help="path to the SQLite file (default data/sector_pulse.db)")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="start the dashboard (default)")
    s.add_argument("--port", type=int)
    s.add_argument("--no-browser", action="store_true")
    i = sub.add_parser("ingest", help="add a scan from a file")
    i.add_argument("file")
    i.add_argument("--date", help="YYYY-MM-DD (default: from the file name, else today in IST)")
    i.add_argument("--time", help="capture time HH:MM IST (default: from the file name)")
    i.add_argument("--tf", help="candle timeframe in minutes (default: from the file name, else 15)")
    i.add_argument("--dataset", default="live")
    dm = sub.add_parser("demo", help="reload the demo day, or remove it with --remove")
    dm.add_argument("--remove", action="store_true", help="remove the demo day; live scans stay")
    rs = sub.add_parser("reset", help="delete every scan (live and demo) and start empty")
    rs.add_argument("--yes", action="store_true", help="confirm the reset")
    sub.add_parser("reprocess", help="re-read stored pastes with the current metric registry")
    sub.add_parser("reload-map", help="re-read the sector map and overrides")
    sub.add_parser("days", help="list stored days")
    args = ap.parse_args(argv)

    conn, cfg, db_path = open_db(args.db)
    cmd = args.cmd or "serve"

    if cmd == "serve":
        from sdash.demo import seed_on_first_run
        n = seed_on_first_run(conn, cfg)
        if n:
            print(f"  First run: loaded the demo day ({n} scans). Remove it from the Data tab when you like.")
        conn.close()
        from sdash.server import serve
        port = getattr(args, "port", None) or cfg["port"]
        serve(db_path, cfg, port, open_browser=not getattr(args, "no_browser", False))
    elif cmd == "ingest":
        p = Path(args.file)
        fdate, ftime, ftf = ingest.meta_from_filename(p.name)
        date = args.date or fdate or now_ist().strftime("%Y-%m-%d")
        time = args.time or ftime
        if not time:
            sys.exit("Capture time is missing: pass --time HH:MM (IST) or name the file like 2026-11-27_1215_15m.tsv")
        tf = args.tf or ftf or cfg["default_timeframe_min"]
        res = ingest.ingest(conn, cfg, dataset=args.dataset, date=date, time=time, timeframe=tf,
                            file_bytes=p.read_bytes(), filename=p.name)
        print(f"{'Replaced' if res['replaced'] else 'Added'} {res['dataset']} {res['date']} {res['time']} "
              f"({res['candles']} candles, {res['rows']} rows)")
        for w in res["warnings"]:
            print("  !", w)
    elif cmd == "demo":
        from sdash.demo import load_demo, remove_demo
        if args.remove:
            print(f"Removed {remove_demo(conn)} demo scans. Your live scans are untouched.")
        else:
            print(f"Loaded {load_demo(conn, cfg)} demo scans.")
    elif cmd == "reset":
        from sdash.demo import reset_all
        if not args.yes:
            sys.exit("This deletes every scan, live and demo. Run it again with --yes to confirm:\n"
                     "  python app.py reset --yes")
        print(f"Deleted {reset_all(conn)} scans. The database is empty and the demo will not come back.")
    elif cmd == "reprocess":
        for r in ingest.reprocess_all(conn, cfg):
            print(f"  {r['dataset']} {r['date']} {r['time']}: {r['rows']} rows, {r['warnings']} warning(s)")
    elif cmd == "reload-map":
        print(db.load_reference(conn, cfg))
    elif cmd == "days":
        for d in analytics.list_days(conn):
            print(f"  {d['dataset']:8s} {d['date']}  {d['scans']:3d} scans  {d['first']}-{d['last']}")


if __name__ == "__main__":
    main()
