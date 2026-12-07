"""Serve a read-only, server-rendered view of the running Market Pulse feed."""

import argparse
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from threading import Lock, Thread
from time import monotonic
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

BASE = "http://127.0.0.1:8766/"
IST = timezone(timedelta(hours=5, minutes=30))
REFRESH_SECONDS = 20
PORT = 8767
COLLECTOR_STATUS = Path(__file__).resolve().parents[1] / "runtime/collector_status.json"
FEED_MARKER = "<!-- kite-feed -->"
TABLE_SCRIPT = Path(__file__).resolve().parents[1] / "src/market_pulse/web/static/live_table.js"


def read_market(path):
    with urlopen(BASE + path, timeout=45) as response:
        return json.load(response)


def feed_status():
    try:
        data = json.loads(COLLECTOR_STATUS.read_text(encoding="utf-8"))
        quote = datetime.fromisoformat(data["last_exchange_ist"]).astimezone(IST)
        update = datetime.fromisoformat(data["updated_ist"]).astimezone(IST)
    except (OSError, ValueError, KeyError, TypeError):
        return "Kite quote time unavailable."
    now = datetime.now(IST)
    state = data.get("stage")
    current = now - update < timedelta(minutes=1) and quote.date() == now.date()
    if state == "collecting" and current:
        return f"Kite connected · Latest exchange quote {quote:%H:%M:%S} IST."
    return f"Last exchange quote {quote:%d %b at %H:%M:%S} IST."


def link(instrument):
    if instrument is None:
        return '<span class="muted">Unavailable</span>'
    path = "chart?" + urlencode({"instrument": instrument["id"], "interval": 1})
    return f'<a href="{escape(BASE + path, quote=True)}">{escape(instrument["symbol"])}</a>'


def reading(row, key, suffix=""):
    value = row.get("m", {}).get(key, [None])[-1]
    return "—" if value is None else f"{value:,.2f}{suffix}"


def table_page(roster, board, seen_at):
    stocks = sorted((row for row in roster if not row["benchmark"] and row["resolved"]),
                    key=lambda row: row["symbol"])
    listed_months = sorted({leg["expiry"][:7] for stock in stocks for leg in stock["instruments"] if leg.get("expiry")})
    near_month = listed_months[0] if listed_months else None
    if near_month:
        year, month = map(int, near_month.split("-"))
        next_month = f"{year + (month == 12):04d}-{month % 12 + 1:02d}"
    else:
        next_month = None
    readings = {row["sym"]: row for row in board["stocks"]}
    cash_count = near_count = next_count = 0
    rows = []
    for stock in stocks:
        symbol = stock["symbol"]
        row = readings.get(symbol, {})
        cash = next((i for i in stock["instruments"] if i["id"] == stock["cash"]), None)
        futures = {i["expiry"][:7]: i for i in stock["instruments"] if i.get("expiry")}
        near, following = futures.get(near_month), futures.get(next_month)
        cash_count += cash is not None
        near_count += near is not None
        next_count += following is not None
        cells = [reading(row, "close"), reading(row, "price_pct", "%"), reading(row, "oi_pct", "%"),
                 escape(stock["sector"]), escape(stock["industry"]), link(cash), link(near), link(following)]
        rows.append(f'<tr><th scope="row">{escape(symbol)}</th>' + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
    scan = board["scans"][-1] if board["scans"] else None
    status = f"Stock prices refreshed {seen_at:%d %b %Y at %H:%M:%S} IST."
    if scan:
        length = scan["tf"]
        closing = datetime.strptime(scan["time"], "%H:%M")
        opening = closing - timedelta(minutes=length)
        state = "forming" if scan.get("forming") else "complete"
        status += f" Latest {length}-minute scan {opening:%H:%M}–{closing:%H:%M} IST ({state})."
    else:
        status += " The session has no saved scan yet."
    cols = ("Stock", "Cash price ₹", "Price change", "OI change", "NSE sector", "NSE industry", "Cash", "Near", "Next")
    header = "".join(f'<th scope="col">{name}</th>' for name in cols)
    coverage = f"{len(stocks)} stocks · {cash_count} cash · {near_count} near · {next_count} next"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Market Pulse · Live stock table</title><style>
:root{{color-scheme:light dark}}body{{font:15px system-ui,sans-serif;margin:24px}}h1{{font-size:26px;margin-bottom:5px}}
p{{margin:8px 0 16px}}a{{color:LinkText}}.table{{max-height:74vh;overflow:auto;border:1px solid GrayText}}
table{{border-collapse:collapse;width:100%;white-space:nowrap}}th,td{{padding:7px 10px;text-align:left;border-bottom:1px solid color-mix(in srgb,GrayText 35%,transparent)}}
thead{{position:sticky;top:0;background:Canvas}}.muted{{color:GrayText}}td:nth-child(n+2):nth-child(-n+4){{font-variant-numeric:tabular-nums;text-align:right}}
</style></head><body><h1>Market Pulse · Live stock table</h1>{FEED_MARKER}<p>{escape(status)}</p><p><strong>{escape(coverage)}</strong></p>
<p><a href="{BASE}">Open full dashboard</a></p><div class="table"><table><thead><tr>{header}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></body></html>"""


class LiveTable:
    def __init__(self, seed):
        self.lock = Lock()
        self.next_refresh = 0.0
        self.busy = False
        self.error = ""
        self.content = seed or (
            '<meta charset="utf-8"><title>Market Pulse · Live stock table</title><body>'
            f'<h1>Market Pulse · Live stock table</h1>{FEED_MARKER}<p>Waiting for prices.</p>'
            f'<p><a href="{BASE}">Open full dashboard</a></p></body>'
        )

    def refresh(self):
        try:
            now = datetime.now(IST)
            roster = read_market("api/watchlist")
            board = read_market(f"api/day?dataset=live&date={now.date()}&overview=1")
            content = table_page(roster, board, datetime.now(IST))
            with self.lock:
                self.content = content
                self.error = ""
        except (OSError, KeyError, ValueError, IndexError) as error:
            with self.lock:
                self.error = "<p role='status'>The dashboard could not refresh prices. Check the time on the last update.</p>"
            print(f"Market table refresh failed ({type(error).__name__}).", flush=True)
        finally:
            with self.lock:
                self.next_refresh = monotonic() + REFRESH_SECONDS / 2
                self.busy = False

    def page(self):
        with self.lock:
            if not self.busy and monotonic() >= self.next_refresh:
                self.busy = True
                Thread(target=self.refresh, daemon=True).start()
            content, error = self.content, self.error
        content = content.replace(FEED_MARKER, f"<p>{escape(feed_status())}</p>" + error, 1)
        return content.replace("</body>", f'<script defer src="/live_table.js" data-delay="{REFRESH_SECONDS}"></script></body>').encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, help="Initial snapshot while the first live request runs")
    args = parser.parse_args()
    seed = args.seed.read_text(encoding="utf-8") if args.seed else ""
    seed = re.sub(r'<meta\s+http-equiv="refresh"[^>]*>', '', seed, flags=re.IGNORECASE)
    if seed and FEED_MARKER not in seed:
        seed = seed.replace("</h1>", "</h1>" + FEED_MARKER, 1)
    live = LiveTable(seed)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.headers.get("Host") not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}:
                self.send_error(403)
            elif urlsplit(self.path).path not in {"/", "/live_table.js"}:
                self.send_error(404)
            else:
                script = urlsplit(self.path).path == "/live_table.js"
                body = TABLE_SCRIPT.read_bytes() if script else live.page()
                self.send_response(200)
                self.send_header("Content-Type", ("text/javascript" if script else "text/html") + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                try:
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
