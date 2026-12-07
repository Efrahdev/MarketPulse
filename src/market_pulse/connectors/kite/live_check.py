"""Sign in to Kite on this PC and check live SBIN cash and futures data."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
from getpass import getpass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import secrets
import struct
from time import monotonic, time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import requests
from websockets.sync.client import connect


API = "https://api.kite.trade"
REDIRECT = "http://127.0.0.1:8765/kite/callback"
IST = timezone(timedelta(hours=5, minutes=30))
STATUS = (Path(__file__).resolve().parents[4] / "runtime"
          / "live_check_status.json")


class CheckError(Exception):
    pass


def report(stage, **details):
    """Write only diagnostic outcomes, with no credentials or market prices."""
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps({"checked_ist": datetime.now(IST).isoformat(timespec="seconds"),
                                "stage": stage, **details}, indent=2), encoding="utf-8")
    temp.replace(STATUS)


def request(session, method, path, **kwargs):
    try:
        response = session.request(method, API + path, timeout=10, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        raise CheckError(f"Kite HTTPS connection failed ({type(exc).__name__}).") from None
    if response.status_code != 200:
        raise CheckError(f"Kite returned HTTP {response.status_code} for {path}.")
    return response


def receive_login(login_url, state):
    """Receive Kite's browser redirect on the registered loopback address."""
    redirect = urlsplit(REDIRECT)
    received = []

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The request URL contains the one-time token.

        def do_GET(self):
            callback = urlsplit(self.path)
            values = parse_qs(callback.query)
            tokens = values.get("request_token", [])
            valid = (self.headers.get("Host") == redirect.netloc and callback.path == redirect.path
                     and values.get("state") == [state] and values.get("status") == ["success"]
                     and len(tokens) == 1)
            if valid:
                received.append(tokens[0])
                page = ("<h1>Kite returned to this laptop</h1><p>The live feed check is now running.</p>"
                        "<p>Leave the black Zerodha window open for the result.</p>"
                        "<script>history.replaceState(null,'',location.pathname)</script>")
            else:
                page = "<h1>Waiting for the Kite login</h1><p>Use the Kite tab opened by the checker.</p>"
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(page.encode("utf-8"))

    class LoopbackServer(HTTPServer):
        allow_reuse_address = False

    try:
        listener = LoopbackServer((redirect.hostname, redirect.port), Callback)
    except OSError:
        print("Port 8765 is busy. After approving Kite, copy the entire browser address", flush=True)
        print("and paste it into this window only. The paste is hidden.", flush=True)
        if not webbrowser.open(login_url):
            raise CheckError("Windows could not open the Kite login page.")
        callback = urlsplit(getpass("Paste the browser address here: ").strip())
        values = parse_qs(callback.query)
        tokens = values.get("request_token", [])
        if (callback._replace(query="", fragment="").geturl() != REDIRECT
                or values.get("state") != [state] or values.get("status") != ["success"] or len(tokens) != 1):
            raise CheckError("The browser address did not contain the result from this Kite login.")
        return tokens[0]

    with listener:
        listener.timeout = 0.5
        report("waiting_for_browser")
        print("Approve the login in the Kite tab. Leave this window open for the live feed check.", flush=True)
        if not webbrowser.open(login_url):
            raise CheckError("Windows could not open the Kite login page.")
        deadline = monotonic() + 300
        while not received and monotonic() < deadline:
            listener.handle_request()
    if not received:
        raise CheckError("The Kite login did not return to this laptop within five minutes.")
    return received[0]


def sign_in(session):
    print("Have the API Key and API Secret from My Apps ready. Entries are hidden.", flush=True)
    api_key = getpass("API Key: ").strip()
    secret = getpass("API Secret: ").strip()
    if not api_key or not secret:
        raise CheckError("Both the API Key and the API Secret are required.")

    state = secrets.token_urlsafe(24)
    params = urlencode({"v": 3, "api_key": api_key, "redirect_params": urlencode({"state": state})})
    token = receive_login("https://kite.zerodha.com/connect/login?" + params, state)
    checksum = hashlib.sha256((api_key + token + secret).encode()).hexdigest()
    result = request(session, "POST", "/session/token", data={
        "api_key": api_key, "request_token": token, "checksum": checksum,
    }).json()
    access_token = (result.get("data") or {}).get("access_token")
    if result.get("status") != "success" or not access_token:
        raise CheckError("Kite did not return an access token.")
    session.headers["Authorization"] = f"token {api_key}:{access_token}"
    print("Kite sign-in verified.", flush=True)
    report("signed_in")
    return api_key, access_token


def resolve_instruments(session):
    cash_rows = csv.DictReader(request(session, "GET", "/instruments/NSE").text.splitlines())
    cash = next((row for row in cash_rows if row["tradingsymbol"] == "SBIN"
                 and row["instrument_type"] == "EQ"), None)
    future_rows = csv.DictReader(request(session, "GET", "/instruments/NFO").text.splitlines())
    today = datetime.now(IST).date().isoformat()
    futures = sorted((row for row in future_rows if row["instrument_type"] == "FUT"
                     and row["expiry"] >= today
                     and re.fullmatch(r"SBIN\d{2}[A-Z]{3}FUT", row["tradingsymbol"])),
                     key=lambda row: row["expiry"])[:2]
    if not cash or len(futures) != 2:
        raise CheckError("Could not find SBIN cash and two active SBIN futures in Kite's instrument list.")
    return {int(row["instrument_token"]): row for row in [cash, *futures]}


def packets(frame):
    if len(frame) <= 1:
        return  # Heartbeat or empty frame.
    count = struct.unpack_from(">H", frame)[0]
    offset = 2
    for _ in range(count):
        if offset + 2 > len(frame):
            raise CheckError("Incomplete Kite packet header.")
        size = struct.unpack_from(">H", frame, offset)[0]
        start = offset + 2
        offset = start + size
        if offset > len(frame):
            raise CheckError("Incomplete Kite quote packet.")
        if size == 184:
            yield struct.unpack_from(">16I", frame, start)


def live_check(api_key, access_token, instruments):
    symbols = {token: row["tradingsymbol"] for token, row in instruments.items()}
    tokens = list(symbols)
    print("Checking fresh live prices, volume and futures OI for " + ", ".join(symbols.values()), flush=True)
    report("connecting", instruments=list(symbols.values()))
    verified = set()
    try:
        params = urlencode({"api_key": api_key, "access_token": access_token})
        with connect("wss://ws.kite.trade/?" + params, open_timeout=10, close_timeout=2) as socket:
            socket.send(json.dumps({"a": "subscribe", "v": tokens}))
            socket.send(json.dumps({"a": "mode", "v": ["full", tokens]}))
            report("connected", instruments=list(symbols.values()))
            deadline = monotonic() + 45
            while len(verified) < len(tokens):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                try:
                    message = socket.recv(timeout=remaining)
                except TimeoutError:
                    break
                if isinstance(message, str):
                    if json.loads(message).get("type") == "error":
                        raise CheckError("Kite signalled a WebSocket error. Check paid Connect on this app.")
                    continue
                for quote in packets(message):
                    token, price, _, _, volume = quote[:5]
                    oi, exchange_time = quote[12], quote[15]
                    if token not in symbols or token in verified or not price or not volume:
                        continue
                    if not -5 <= time() - exchange_time <= 90:
                        continue
                    is_future = instruments[token]["instrument_type"] == "FUT"
                    if is_future and not oi:
                        continue
                    stamp = datetime.fromtimestamp(exchange_time, tz=IST).strftime("%H:%M:%S IST")
                    print(f"Fresh {symbols[token]} at {stamp}, price {price / 100:.2f}, volume {volume}"
                          + (f", OI {oi}" if is_future else ""), flush=True)
                    verified.add(token)
    except CheckError:
        raise
    except Exception as exc:
        # WebSocket exception messages can contain the URL with the access token.
        raise CheckError(f"Kite WebSocket check failed ({type(exc).__name__}).") from None
    missing = [name for token, name in symbols.items() if token not in verified]
    report("live_verified" if not missing else "partial_live_check",
           received=[name for token, name in symbols.items() if token in verified], missing=missing)
    if missing:
        print("Fresh live updates still unverified for " + ", ".join(missing) + ".", flush=True)
        return 2
    print("LIVE CHECK PASSED for SBIN cash and both futures.", flush=True)
    return 0


def historical_check(session, instruments):
    """Fetch today's last completed regular-session candles for the evening check."""
    now = datetime.now(IST)
    opening = now.replace(hour=9, minute=15, second=0, microsecond=0)
    closing = now.replace(hour=15, minute=30, second=0, microsecond=0)
    end = min(now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0), closing)
    step = timedelta(minutes=5)
    if end - opening < step:
        raise CheckError("Today's first five-minute candle has yet to finish.")
    start = max(opening, end - 4 * step)
    coverage = {}
    for token, row in instruments.items():
        futures = row["instrument_type"] == "FUT"
        params = {"from": start.strftime("%Y-%m-%d %H:%M:%S"),
                  "to": (end - step).strftime("%Y-%m-%d %H:%M:%S"), "oi": int(futures)}
        data = request(session, "GET", f"/instruments/historical/{token}/5minute", params=params).json()
        if data.get("status") != "success":
            raise CheckError("Kite did not return historical candles.")
        candles = data["data"]["candles"]
        symbol = row["tradingsymbol"]
        coverage[symbol] = {"candles": len(candles)}
        if futures:
            coverage[symbol]["candles_with_oi"] = sum(len(c) >= 7 and (c[6] or 0) > 0 for c in candles)
        print(f"{symbol}: {coverage[symbol]}", flush=True)
    verified = all(entry["candles"] and entry.get("candles_with_oi", 1) for entry in coverage.values())
    report("history_verified" if verified else "partial_history_check", coverage=coverage)
    return 0 if verified else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="check completed candles after the market closes")
    args = parser.parse_args()
    try:
        report("waiting_for_sign_in")
        with requests.Session() as session:
            session.headers["X-Kite-Version"] = "3"
            api_key, access_token = sign_in(session)
            instruments = resolve_instruments(session)
            if args.history:
                return historical_check(session, instruments)
            return live_check(api_key, access_token, instruments)
    except KeyboardInterrupt:
        report("interrupted")
        return 130
    except (EOFError, CheckError) as exc:
        reason = str(exc) or "Input was closed. Start the check in a local console."
        print(reason, flush=True)
        report("error", reason=reason)
    except Exception as exc:
        reason = f"Live check stopped ({type(exc).__name__})."
        print(reason, flush=True)
        report("error", reason=reason)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
