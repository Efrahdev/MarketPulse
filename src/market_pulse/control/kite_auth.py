"""Kite sign-in started from the Control Centre page, with no console prompt.

The API key and secret are typed into the Control Centre page and passed over the loopback address to
this process. They are held in memory only: the secret is dropped as soon as Kite has exchanged the login
for a session, and nothing (key, secret, request token or access token) is ever written to a file, a log or
a status file. The browser shows the Kite login; Kite sends it back to the registered address
http://127.0.0.1:8765/kite/callback, which this module listens on for five minutes.

The console sign-in (connectors/kite/live_check.py sign_in) is unchanged and still used by the console
launcher (scripts/start_session.cmd).
"""
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import re
import secrets
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from market_pulse.connectors.kite import collector

from .instance import CONTROL_PORT, IST, KITE_CALLBACK_PORT

login = collector.login
LOGIN_SECONDS = 300
_KEY = re.compile(r"[A-Za-z0-9]{6,64}")
CALLBACK_PAGE = """<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><title>Market Pulse - Kite</title>
<style>body{{font:16px system-ui,sans-serif;background:#0f1419;color:#e6e9ef;display:grid;place-items:center;height:90vh}}
main{{max-width:34rem;padding:2rem;border:1px solid #2a3441;border-radius:12px;background:#151c24}}a{{color:#7cc4ff}}</style>
</head><body><main><h1>{title}</h1><p>{text}</p><p><a href="http://127.0.0.1:{port}/">Back to the Control Centre</a></p></main>
<script>history.replaceState(null,'',location.pathname)</script></body></html>"""


class SignInError(Exception):
    pass


class KiteAuth:
    """State machine: not_signed_in -> waiting_for_browser -> exchanging -> (Services) loading_instruments
    -> ready; or failed. `on_session(session, api_key, access_token)` is called on the sign-in thread once
    Kite has issued a session; it raises to fail the sign-in."""

    def __init__(self, on_session):
        self.on_session = on_session
        self.lock = Lock()
        self.stage = "not_signed_in"
        self.error = self.error_at = None
        self.login_url = None
        self.deadline = None
        self.cancel = Event()
        self.thread = None
        self.api_key = self.access_token = None
        self.user = None
        self.signed_in_at = None
        self.verified_at = self.verified_ok_at = None
        self.verify_result = None
        self.verifying = False

    # ---- starting a sign-in ---------------------------------------------------------------------
    def begin(self, api_key, api_secret):
        """Open the callback listener and return the Kite login address for the page to open."""
        api_key, api_secret = (api_key or "").strip(), (api_secret or "").strip()
        if not _KEY.fullmatch(api_key) or not _KEY.fullmatch(api_secret):
            raise SignInError("Enter the API key and API secret from Kite Connect (My Apps); letters and digits only.")
        with self.lock:
            if self.stage in {"exchanging", "loading_instruments"}:
                raise SignInError("A sign-in is already finishing. Wait a few seconds.")
            if self.thread is not None and self.thread.is_alive():
                self.cancel.set()  # a new attempt replaces one still waiting for the browser
        if self.thread is not None:
            self.thread.join(3)
        try:
            listener = _Listener(("127.0.0.1", KITE_CALLBACK_PORT), _Callback)
        except OSError:
            raise SignInError("Port 8765 is busy, so Kite cannot return to this laptop. Close any other Kite "
                              "sign-in window (the live check or a console session) and try again.") from None
        state = secrets.token_urlsafe(24)
        listener.expected_state = state
        listener.received = []
        url = "https://kite.zerodha.com/connect/login?" + urlencode(
            {"v": 3, "api_key": api_key, "redirect_params": urlencode({"state": state})})
        with self.lock:
            self.cancel = Event()
            self.stage, self.error, self.error_at = "waiting_for_browser", None, None
            self.login_url = url
            self.deadline = monotonic() + LOGIN_SECONDS
            self.thread = Thread(target=self._run, args=(listener, api_key, api_secret, self.cancel),
                                 name="kite-sign-in", daemon=True)
            self.thread.start()
        return {"login_url": url, "expires_in_s": LOGIN_SECONDS}

    def _run(self, listener, api_key, api_secret, cancel):
        try:
            with listener:
                listener.timeout = 0.5
                while not listener.received and not cancel.is_set() and monotonic() < self.deadline:
                    listener.handle_request()
            if cancel.is_set():
                return
            if not listener.received:
                raise SignInError("The Kite login was not approved within five minutes. Press Authenticate to try again.")
            self._set(stage="exchanging")
            token = listener.received[0]
            checksum = hashlib.sha256((api_key + token + api_secret).encode()).hexdigest()
            api_secret = None  # not needed again; not kept
            with requests.Session() as session:
                session.headers["X-Kite-Version"] = "3"
                result = login.request(session, "POST", "/session/token", data={
                    "api_key": api_key, "request_token": token, "checksum": checksum}).json()
                data = result.get("data") or {}
                access = data.get("access_token")
                if result.get("status") != "success" or not access:
                    raise SignInError("Kite did not return a session. Check the API secret.")
                session.headers["Authorization"] = f"token {api_key}:{access}"
                with self.lock:
                    self.api_key, self.access_token = api_key, access
                    self.user = data.get("user_id") or None
                    self.signed_in_at = datetime.now(IST)
                    self.verified_at = self.verified_ok_at = self.signed_in_at
                    self.verify_result = "ok"
                    self.stage = "loading_instruments"
                    self.login_url = None
                self.on_session(session, api_key, access)
            self._set(stage="ready")
        except login.CheckError as exc:
            self._fail(str(exc))
        except SignInError as exc:
            self._fail(str(exc))
        except Exception as exc:  # never show exception text: it can contain an authenticated address
            self._fail(f"Sign-in stopped ({type(exc).__name__}).")

    def _set(self, **values):
        with self.lock:
            for key, value in values.items():
                setattr(self, key, value)

    def _fail(self, message):
        with self.lock:
            self.stage, self.error, self.error_at = "failed", message, datetime.now(IST).isoformat(timespec="seconds")
            self.login_url = None
            if self.verify_result != "ok":
                self.api_key = self.access_token = None

    # ---- a session made elsewhere (console sign-in) ----------------------------------------------
    def adopt(self, api_key, access_token):
        with self.lock:
            self.api_key, self.access_token = api_key, access_token
            self.signed_in_at = self.verified_at = self.verified_ok_at = datetime.now(IST)
            self.verify_result, self.stage = "ok", "ready"

    def mark_loading(self):
        self._set(stage="loading_instruments")

    def mark_ready(self):
        self._set(stage="ready")

    def mark_failed(self, message):
        self._fail(message)

    # ---- checking the session is still accepted --------------------------------------------------
    def verify(self, max_age=300, wait=False):
        """Ask Kite (GET /user/profile) at most every `max_age` seconds, on a background thread."""
        with self.lock:
            if self.stage != "ready" or not self.access_token or self.verifying:
                return
            if self.verified_at and (datetime.now(IST) - self.verified_at).total_seconds() < max_age:
                return
            self.verifying = True
            key, token = self.api_key, self.access_token
        worker = Thread(target=self._verify, args=(key, token), name="kite-verify", daemon=True)
        worker.start()
        if wait:
            worker.join(15)

    def _verify(self, key, token):
        result = "unreachable"
        user = None
        try:
            response = requests.get(login.API + "/user/profile", timeout=10, allow_redirects=False,
                                    headers={"X-Kite-Version": "3", "Authorization": f"token {key}:{token}"})
            if response.status_code == 200:
                result = "ok"
                user = (response.json().get("data") or {}).get("user_id")
            elif response.status_code in (401, 403):
                result = "rejected"
        except (requests.RequestException, ValueError):
            pass
        with self.lock:
            self.verifying = False
            self.verified_at = datetime.now(IST)
            self.verify_result = result
            if result == "ok":
                self.verified_ok_at = self.verified_at
                self.user = user or self.user
            elif result == "rejected":
                self.error = "Kite no longer accepts this session (they end at about 6 AM the next day)."
                self.error_at = self.verified_at.isoformat(timespec="seconds")

    def credentials(self):
        with self.lock:
            return (self.api_key, self.access_token) if self.stage == "ready" else (None, None)

    def status(self):
        with self.lock:
            left = max(0, self.deadline - monotonic()) if self.stage == "waiting_for_browser" and self.deadline else None
            return {"stage": self.stage, "error": self.error, "error_at": self.error_at,
                    "login_url": self.login_url if self.stage == "waiting_for_browser" else None,
                    "expires_in_s": round(left) if left is not None else None,
                    "user": self.user,
                    "signed_in_at": self.signed_in_at.isoformat(timespec="seconds") if self.signed_in_at else None,
                    "verified_at": self.verified_at.isoformat(timespec="seconds") if self.verified_at else None,
                    "verified_ok_at": self.verified_ok_at.isoformat(timespec="seconds") if self.verified_ok_at else None,
                    "verify": self.verify_result}


class _Listener(HTTPServer):
    allow_reuse_address = False


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # the address holds a one-time token: never logged

    def do_GET(self):
        url = urlsplit(self.path)
        values = parse_qs(url.query)
        tokens = values.get("request_token", [])
        server = self.server
        valid = (self.headers.get("Host") == f"127.0.0.1:{KITE_CALLBACK_PORT}" and url.path == "/kite/callback"
                 and values.get("state") == [server.expected_state] and values.get("status") == ["success"]
                 and len(tokens) == 1 and not server.received)
        if valid:
            server.received.append(tokens[0])
            page = CALLBACK_PAGE.format(title="Kite sign-in received",
                                        text="You can close this tab. The Control Centre shows when the session is ready.",
                                        port=CONTROL_PORT)
        else:
            page = CALLBACK_PAGE.format(title="Waiting for the Kite login",
                                        text="Use the Kite tab opened from the Control Centre.", port=CONTROL_PORT)
        body = page.encode("utf-8")
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)
