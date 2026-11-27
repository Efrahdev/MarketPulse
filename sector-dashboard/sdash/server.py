"""Local web server (standard library only). Binds to 127.0.0.1, so nothing leaves the laptop."""
from __future__ import annotations

import base64
import json
import mimetypes
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import analytics, db, ingest
from datetime import datetime

from .util import IST, now_ist

STATIC = db.ROOT / "static"
MAX_BODY = 25 * 1024 * 1024


class App:
    def __init__(self, db_path: Path, cfg: dict):
        self.db_path = db_path
        self.cfg = cfg
        self.lock = threading.Lock()  # one writer at a time

    def conn(self):
        return db.connect(self.db_path)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SectorPulse/1.0"

        def log_message(self, fmt, *args):  # quiet console
            pass

        # -------------------------------------------------- helpers
        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8"))

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ingest.IngestError("upload too large (25 MB limit)")
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        # -------------------------------------------------- GET
        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    return self._static("index.html")
                if u.path.startswith("/static/"):
                    return self._static(u.path[len("/static/"):])
                if u.path == "/api/version":
                    with app.conn() as c:
                        return self._json({"version": db.data_version(c)})
                if u.path == "/api/meta":
                    with app.conn() as c:
                        return self._json({
                            "version": db.data_version(c), "days": analytics.list_days(c),
                            "metrics": db.metrics(c), "config": app.cfg,
                            "today_ist": now_ist().strftime("%Y-%m-%d"),
                        })
                if u.path == "/api/day":
                    with app.conn() as c:
                        return self._json(analytics.build_day(c, q.get("dataset", "live"), q.get("date", ""), app.cfg))
                if u.path == "/api/export.csv":
                    return self._export(q)
                return self._json({"error": "not found"}, 404)
            except Exception as e:  # keep the server alive, report the error
                traceback.print_exc()
                return self._json({"error": str(e)}, 500)

        def _static(self, rel):
            root = STATIC.resolve()
            p = (STATIC / rel).resolve()
            if root not in p.parents or not p.is_file():
                return self._json({"error": "not found"}, 404)
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if p.suffix == ".js":
                ctype = "text/javascript"
            self._send(200, p.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

        def _export(self, q):
            ds, date = q.get("dataset", "live"), q.get("date", "")
            with app.conn() as c:
                rows = c.execute(
                    "SELECT trade_date, capture_time, candles, symbol, klass, sector, industry, metric, value, raw "
                    "FROM v_observation WHERE dataset = ? AND trade_date = ? ORDER BY capture_time, symbol, metric",
                    (ds, date)).fetchall()
            import csv
            import io
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["date", "capture_time", "candles", "symbol", "class", "sector", "industry", "metric", "value", "raw"])
            w.writerows(rows)
            self._send(200, buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="scans_{ds}_{date}.csv"'})

        # -------------------------------------------------- POST
        def do_POST(self):
            u = urlparse(self.path)
            try:
                body = self._body()
                if u.path == "/api/ingest":
                    fb = base64.b64decode(body["file_b64"]) if body.get("file_b64") else None
                    with app.lock, app.conn() as c:
                        res = ingest.ingest(c, app.cfg, dataset=body.get("dataset") or "live",
                                            date=body.get("date"), time=body.get("time"),
                                            timeframe=body.get("timeframe"), text=body.get("text"),
                                            file_bytes=fb, filename=body.get("filename"))
                    return self._json(res)
                if u.path == "/api/delete-snapshot":
                    with app.lock, app.conn() as c:
                        return self._json({"ok": ingest.delete_snapshot(c, int(body["id"]))})
                if u.path == "/api/delete-dataset":
                    with app.lock, app.conn() as c:
                        return self._json({"ok": True, "deleted": ingest.delete_dataset(c, str(body["dataset"]))})
                if u.path == "/api/remove-demo":
                    from .demo import remove_demo
                    with app.lock, app.conn() as c:
                        return self._json({"ok": True, "deleted": remove_demo(c)})
                if u.path == "/api/reset-all":
                    from .demo import reset_all
                    if body.get("confirm") != "DELETE":
                        return self._json({"ok": False, "error": "Type DELETE to confirm."}, 400)
                    with app.lock, app.conn() as c:
                        return self._json({"ok": True, "deleted": reset_all(c)})
                if u.path == "/api/load-demo":
                    from .demo import load_demo
                    with app.lock, app.conn() as c:
                        return self._json({"ok": True, "loaded": load_demo(c, app.cfg)})
                if u.path == "/api/reload-reference":
                    with app.lock, app.conn() as c:
                        return self._json({"ok": True, **db.load_reference(c, app.cfg)})
                return self._json({"error": "not found"}, 404)
            except (ingest.IngestError, ValueError, KeyError) as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                traceback.print_exc()
                return self._json({"ok": False, "error": str(e)}, 500)

    return Handler


def inbox_loop(app: App, inbox: Path, stop: threading.Event):
    """Optional: CSV files saved into inbox/ are ingested automatically and moved to inbox/done/.

    The capture time is required, as in the upload panel: name the file like 2026-11-27_1215_15m.csv.
    A missing date means the day the file was saved (IST); a missing timeframe means the default.
    """
    done, failed = inbox / "done", inbox / "failed"
    while not stop.is_set():
        try:
            for p in sorted(inbox.iterdir()):
                if not p.is_file() or p.suffix.lower() != ".csv":
                    continue
                if time.time() - p.stat().st_mtime < 2:  # still being written
                    continue
                date, hhmm, tf = ingest.meta_from_filename(p.name)
                mtime = datetime.fromtimestamp(p.stat().st_mtime, IST)
                date = date or mtime.strftime("%Y-%m-%d")
                tf = tf or app.cfg["default_timeframe_min"]
                try:
                    if not hhmm:
                        raise ingest.IngestError("No capture time in the file name. Name it like 2026-11-27_1215_15m.csv "
                                                 "(date, HHMM in IST, timeframe) or add it with the Add scan panel.")
                    with app.lock, app.conn() as c:
                        ingest.ingest(c, app.cfg, dataset="live", date=date, time=hhmm, timeframe=tf,
                                      file_bytes=p.read_bytes(), filename=p.name)
                    done.mkdir(exist_ok=True)
                    p.replace(done / p.name)
                    print(f"  inbox: ingested {p.name}")
                except Exception as e:  # noqa: BLE001
                    failed.mkdir(exist_ok=True)
                    p.replace(failed / p.name)
                    (failed / (p.name + ".error.txt")).write_text(str(e), encoding="utf-8")
                    print(f"  inbox: FAILED {p.name}: {e}")
        except FileNotFoundError:
            inbox.mkdir(exist_ok=True)
        stop.wait(3)


def serve(db_path: Path, cfg: dict, port: int, open_browser: bool = True):
    app = App(db_path, cfg)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = f"http://127.0.0.1:{port}/"
    stop = threading.Event()
    if cfg.get("inbox_enabled"):
        inbox = db.ROOT / "inbox"
        inbox.mkdir(exist_ok=True)
        threading.Thread(target=inbox_loop, args=(app, inbox, stop), daemon=True).start()
    print(f"\n  Sector Pulse is running at {url}")
    print(f"  Database: {db_path}")
    print("  Press Ctrl+C to stop.\n")
    if open_browser:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")
    finally:
        stop.set()
        httpd.server_close()
