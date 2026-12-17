"""Inside the session process: independent controls for every part, and their real health.

The session process is the only owner of the DuckDB database, so the parts that read or write it run here
as threads: the live collector, Kite minute history, the NSE update, the calculation engines and the web
server. This object starts and stops each of them on request and reports what each is really doing.
It answers /api/control/* on the session's own server (127.0.0.1:8766); the Control Centre (supervisor.py,
port 8767) calls these addresses and never opens the database itself.

One copy of each part: every start checks under one lock that the part is not already running, so pressing
Start twice (or Start All after Start) never makes a second collector, history loop or NSE run.
"""
from collections import deque
from datetime import datetime
import json
from threading import Event, RLock, Thread
from time import monotonic
import traceback

from market_pulse import perf
from market_pulse.admission import ADMISSION
from market_pulse.connectors.kite import collector
from market_pulse.live_minutes import LIVE

from . import clock as market
from . import health
from .instance import IST, ROOT, STOP_FLAG
from .files import EXIT_FILE, last_pipeline_runs, read_json
from .integrity import IntegrityRunner
from .kite_auth import KiteAuth, SignInError



class ControlError(Exception):
    """A refusal with a plain reason (shown on the Control Centre as it is)."""


class LiveConnection:
    """Keep the legacy collector's final checkpoint for process-wide shutdown."""

    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, statement, *args):
        if statement != "CHECKPOINT":
            return self.cursor.execute(statement, *args)
        return None


class Services:
    def __init__(self, db, server, *, mode, until, symbols=(), history_loop, backup_after_close, resolve_kite):
        self.db = db
        self.server = server
        self.mode = mode                      # managed | offline | console
        self.until = until                    # collector's daily stop (a clock time, IST)
        self.symbols = tuple(symbols or ())
        self.history_loop = history_loop
        self.backup_after_close = backup_after_close
        self.resolve_kite = resolve_kite
        self.lock = RLock()
        self.shutdown = Event()
        self.stopping = None
        self.auth = KiteAuth(self._on_session)
        self.kite = None
        self.collector_thread = None
        self.collector_halt = Event()
        self.collector_token = None           # the Kite token the running (or last) collector was started with
        self.collector_refused = False        # the last collector stopped because Kite refused its token
        self.history_thread = None
        self.history_stop, self.history_final, self.history_rerun = Event(), Event(), Event()
        self.wrote_today = None               # a day on which this process collected or synced minutes
        self.pending_start_all = False
        self.start_all_thread = None
        self.integrity = IntegrityRunner(db)
        self.activity = deque(maxlen=120)
        self.server_perf = (0.0, [])
        self.started = datetime.now(IST)

    # ---- small helpers --------------------------------------------------------------------------
    @property
    def page_sign_in(self):
        return self.mode in {"managed", "offline"}

    def note(self, text):
        stamp = datetime.now(IST).isoformat(timespec="seconds")
        self.activity.append({"at": stamp, "text": text})
        print(f"[Control Centre] {text}", flush=True)

    def collector_alive(self):
        return self.collector_thread is not None and self.collector_thread.is_alive()

    def history_alive(self):
        return self.history_thread is not None and self.history_thread.is_alive()

    def rotation(self):
        return getattr(self.server, "rotation", None)

    # ---- Kite sign-in ---------------------------------------------------------------------------
    def sign_in_from_page(self, api_key, api_secret):
        if not self.page_sign_in:
            raise ControlError("This copy was started from a console window: sign in there.")
        try:
            result = self.auth.begin(api_key, api_secret)
        except SignInError as exc:
            raise ControlError(str(exc)) from None
        self.note("Kite sign-in started; waiting for approval in the Kite tab.")
        return result

    def _on_session(self, session, api_key, access_token):
        """Called by KiteAuth once Kite issued a session: load the instrument lists (as the console does)."""
        day = datetime.now(IST).date()
        with self.db.cursor() as cursor:
            selected, jobs, mapping, missing, headers = self.resolve_kite(cursor, session, day, self.symbols)
        with self.lock:
            self.kite = {"key": api_key, "token": access_token, "selected": selected, "jobs": jobs,
                         "missing": missing, "headers": headers, "day": day}
        self.note(f"Kite session verified: {len(selected)} live instruments, {len(jobs)} history instruments.")
        self.auth.mark_ready()  # before Start All continues, which checks the sign-in
        self.renew_collector(access_token)
        if self.pending_start_all:
            self.pending_start_all = False
            self.start_all(after_sign_in=True)

    def adopt_console_sign_in(self, key, token, selected, jobs, missing, headers):
        with self.lock:
            self.kite = {"key": key, "token": token, "selected": selected, "jobs": jobs, "missing": missing,
                         "headers": headers, "day": datetime.now(IST).date()}
        self.auth.adopt(key, token)

    def signed_in(self):
        with self.lock:
            return self.kite is not None and self.kite["day"] == datetime.now(IST).date() \
                and self.auth.status()["stage"] == "ready"

    def _need_kite(self):
        if not self.signed_in():
            raise ControlError("Sign in to Kite first (Zerodha Authentication).")
        return self.kite

    # ---- live collector -------------------------------------------------------------------------
    def start_collector(self):
        with self.lock:
            if self.collector_alive():
                raise ControlError("The live collector is already running.")
            kite = self._need_kite()
            now = datetime.now(IST)
            if not market.market_clock(now)["collect_possible"]:
                raise ControlError(f"Live collection runs on trading days until {self.until:%H:%M} IST.")
            until = market.at(now.date(), self.until)
            if until <= now:
                raise ControlError(f"Today's live stop time ({self.until:%H:%M}) has passed.")
            if STOP_FLAG.exists():
                STOP_FLAG.unlink(missing_ok=True)
                self.note("Removed runtime\\stop_collection (pressing Start means resume).")
            self.collector_halt = Event()
            self.collector_token, self.collector_refused = kite["token"], False
            self.collector_thread = Thread(target=self._collect, args=(kite, until, self.collector_halt),
                                           name="kite-collector", daemon=True)
            self.collector_thread.start()
        self.note(f"Live collector started (scheduled stop {until:%H:%M}).")
        return {"message": "Live collector starting."}

    def _collect(self, kite, until, halt):
        try:
            with self.db.cursor() as cursor:
                self.wrote_today = datetime.now(IST).date()
                collector.collect(kite["key"], kite["token"], kite["selected"], kite["missing"],
                                  LiveConnection(cursor), until, halt=halt)
            self.note("Live collector stopped; its minutes are saved.")
        except collector.TokenRefused as exc:
            # an expired or revoked session: no traceback, the reason is the whole story
            self.collector_refused = True
            collector.status("error", error=str(exc), subscribed=len(kite["selected"]))
            self.note(f"{exc} The live collector has stopped; a new sign-in restarts it.")
        except Exception as exc:
            print("[Control Centre] Collector stopped; full traceback:\n" + traceback.format_exc(), flush=True)
            message = str(exc) if isinstance(exc, collector.login.CheckError) else f"Collector stopped ({type(exc).__name__})."
            collector.status("error", error=message, subscribed=len(kite["selected"]))
            self.note(message)
        finally:
            if datetime.now(IST) >= until:
                # The scheduled end of the day: one last history pass, then the day's backup (as before).
                if self.history_alive():
                    self.history_final.set()
                    self.history_thread.join()
                self._backup()
            elif self.mode == "console":
                self.stop_history()

    def renew_collector(self, token):
        """After a new Kite sign-in (16 Dec 2026): a collector running on an older token, or one that stopped because
        Kite refused its token, starts again with the new one. The old one saves its minutes and ends first, and
        start_collector refuses while any collector is alive, so there is never a second collector. Returns True when
        a restart was scheduled."""
        with self.lock:
            alive, thread, halt = self.collector_alive(), self.collector_thread, self.collector_halt
            if self.collector_token == token:
                return False          # the same session: running fine, or already refused (retrying cannot help)
            if not alive and not self.collector_refused:
                return False          # stopped on purpose or never started: a sign-in does not start it

        def restart():
            if alive:
                self.note("New Kite sign-in: restarting the live collector with the new session.")
                halt.set()
                thread.join(120)
                if thread.is_alive():
                    self.note("The old live collector is still saving; press Start once it has stopped.")
                    return
            try:
                self.start_collector()
            except ControlError as exc:
                self.note(f"Live collector not restarted ({exc})")
        Thread(target=restart, name="kite-collector-renew", daemon=True).start()
        return True

    def stop_collector(self):
        with self.lock:
            if not self.collector_alive():
                raise ControlError("The live collector is not running.")
            self.collector_halt.set()
        self.note("Stopping the live collector; it saves every minute in memory first.")
        return {"message": "Stopping: the collector saves its minutes, then stops (a few seconds)."}

    # ---- Kite minute history --------------------------------------------------------------------
    def sync_history(self):
        with self.lock:
            kite = self._need_kite()
            if self.history_alive():
                self.history_rerun.set()
                self.note("Kite history: extra pass requested.")
                return {"message": "History is running; a fresh check for missing minutes starts now."}
            self.history_stop, self.history_final, self.history_rerun = Event(), Event(), Event()
            self.history_thread = Thread(target=self._history, args=(kite,), name="kite-history", daemon=True)
            self.history_thread.start()
        self.note("Kite history sync started.")
        return {"message": "History sync started."}

    def _history(self, kite):
        self.wrote_today = datetime.now(IST).date()
        self.history_loop(self.db, kite["headers"], kite["jobs"], self.history_stop, self.history_final,
                          False, self.history_rerun)

    def stop_history(self):
        with self.lock:
            alive = self.history_alive()
            self.history_stop.set()
            self.history_final.set()
        if alive:
            self.note("Stopping Kite history (finishes the current request).")
        return {"message": "History stopping." if alive else "History was not running."}

    # ---- NSE end-of-day update -----------------------------------------------------------------
    def update_nse(self):
        try:
            state = self.server.nightly.start("full")
        except ValueError as exc:
            raise ControlError(str(exc)) from None
        if state.get("queued"):  # market hours: it starts by itself when they end (nse/pipeline.Nightly)
            at = state["queued"]["starts_at"]
            self.note(f"NSE end-of-day update queued for {at}.")
            return {"message": f"NSE update waits for {at} (market hours). Run it now from Setup if needed."}
        self.note("NSE end-of-day update started.")
        return {"message": "NSE update started: download, check, import, rebuild."}

    # ---- calculation engine slot ----------------------------------------------------------------
    def engine_status(self):
        engine = self.rotation()
        if engine is None or not hasattr(engine, "status"):
            return None
        try:
            status = dict(engine.status())
        except Exception as exc:
            return {"running": False, "stage": "error", "detail": f"status() failed ({type(exc).__name__})",
                    "last_error": {"at": None, "detail": f"status() failed ({type(exc).__name__})"}}
        status["run_now_supported"] = callable(getattr(engine, "run_now", None))
        return status

    def run_engine(self):
        engine = self.rotation()
        if engine is None or not callable(getattr(engine, "run_now", None)):
            raise ControlError("The Market Intelligence Engine is not installed in this copy.")
        result = engine.run_now()  # queues one step on the engine's own thread and returns at once
        self.note("Market Intelligence Engine: run requested.")
        return {"message": "Engine run requested.", "result": result}

    def calculations(self):
        facts = {}
        store = getattr(self.server, "bar_store", None)
        if store is not None:
            try:
                memory = store.memory()
                facts["charts"] = memory["entries"]
                facts["chart_mb"] = memory["bytes"] / 1048576
            except Exception:
                facts["charts"], facts["chart_mb"] = len(getattr(store, "entries", {})), 0.0
        prebuild = getattr(self.server, "prebuild", None)
        if prebuild is not None:
            facts["prebuild_builds"] = getattr(prebuild, "builds", 0)
            facts["prebuild_failures"] = getattr(prebuild, "failures", 0)
        return facts

    # ---- Start All (the in-session part) -------------------------------------------------------
    def start_all(self, after_sign_in=False):
        """Start every part that applies now. Without a Kite session the rest waits for the sign-in."""
        if not self.signed_in():
            if self.page_sign_in:
                self.pending_start_all = True
                return {"message": "Sign in to Kite: the rest starts by itself once Kite accepts the login.",
                        "needs_sign_in": True}
            raise ControlError("Sign in from the console window first.")
        with self.lock:
            if self.start_all_thread is not None and self.start_all_thread.is_alive():
                return {"message": "Start All is already running."}
            self.start_all_thread = Thread(target=self._start_all, name="start-all", daemon=True)
            self.start_all_thread.start()
        return {"message": "Starting every part that applies now."}

    def _start_all(self):
        clock = market.market_clock()
        steps = [("history", self.sync_history)]
        if clock["collect_possible"]:
            steps.insert(0, ("collector", self.start_collector))
        for name, action in steps:
            if name == "collector" and self.collector_alive():
                continue
            try:
                action()
            except ControlError as exc:
                self.note(f"Start All: {name} not started ({exc})")
        # NSE: only when the database is behind what NSE has published (measured, not assumed).
        self.integrity.start()
        deadline = monotonic() + 120
        while self.integrity.running() and monotonic() < deadline:
            self.shutdown.wait(1)
        nse = ((self.integrity.latest(auto=False).get("result") or {}).get("nse") or {})
        if nse.get("trading_days_behind") and not self.server.nightly.status().get("running"):
            try:
                self.update_nse()
            except ControlError as exc:
                self.note(f"Start All: NSE update not started ({exc})")
        elif nse:
            self.note("Start All: NSE data already up to date; no update needed.")
        if self.rotation() is not None:
            try:
                self.run_engine()
            except Exception as exc:
                self.note(f"Start All: engine run not requested ({type(exc).__name__})")

    # ---- shutdown -------------------------------------------------------------------------------
    def request_shutdown(self, reason="Stop All"):
        with self.lock:
            if self.stopping is None:
                self.stopping = {"since": datetime.now(IST).isoformat(timespec="seconds"), "reason": reason}
                self.note(f"Graceful stop requested ({reason}).")
            self.pending_start_all = False
        self.shutdown.set()
        nightly = self.server.nightly.status().get("running")
        return {"message": "Stopping: saving live minutes, finishing history, then closing."
                + (" The NSE update in progress finishes its step first." if nightly else "")}

    def close(self):
        """Stop the threads in a safe order: the collector saves first, then history stops between requests."""
        self.auth.cancel.set()
        collector_ran = self.collector_thread is not None
        if self.collector_alive():
            print("Stopping and saving collected candles.", flush=True)
            self.collector_halt.set()
            self.collector_thread.join(120)
        self.stop_history()
        if self.history_thread is not None:
            self.history_thread.join(60)
        if self.start_all_thread is not None:
            self.start_all_thread.join(5)
        return collector_ran

    def _backup(self):
        try:
            with self.db.cursor() as cursor:
                return self.backup_after_close(cursor, self.server.nightly)
        except Exception as exc:
            self.note(f"Nightly backup failed ({type(exc).__name__}). Collected data is unchanged.")
            return None

    def final_backup(self):
        """At close: the day's backup if this process changed minutes today (collector or history)."""
        if self.wrote_today == datetime.now(IST).date():
            return self._backup()
        return None

    @staticmethod
    def write_exit(**facts):
        payload = {"at": datetime.now(IST).isoformat(timespec="seconds"), "pid": perf.IDENTITY["pid"], **facts}
        try:
            EXIT_FILE.parent.mkdir(parents=True, exist_ok=True)
            temporary = EXIT_FILE.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
            temporary.replace(EXIT_FILE)
        except OSError:
            pass

    # ---- status ---------------------------------------------------------------------------------
    def tick_freshness(self, now_epoch=None):
        builder = LIVE.builder
        if builder is None or not hasattr(builder, "tick_ages"):
            return None
        ages = builder.tick_ages(now_epoch)
        ticking = sum(1 for _, seconds in ages if seconds is not None and seconds <= 120)
        quiet = sorted(((name, seconds) for name, seconds in ages
                        if seconds is not None and seconds > health.QUIET_SECONDS), key=lambda item: -item[1])
        return {"ticking": ticking, "quiet": quiet, "subscribed": len(ages)}

    def perf_rows(self):
        stamp, rows = self.server_perf
        if monotonic() - stamp > 15:
            since = datetime.now().timestamp() - 300
            rows = [row for row in perf.RECORDER.summary(since)
                    if row["kind"] in {"request", "process"}]
            self.server_perf = (monotonic(), rows)
        return rows

    def status(self):
        now = datetime.now(IST)
        clock = market.market_clock(now)
        self.auth.verify()
        auth_state = self.auth.status()
        kite = self.kite or {}
        if kite:
            auth_state.update(instruments=len(kite.get("selected") or ()), history_jobs=len(kite.get("jobs") or ()))
        signed = self.signed_in()
        integrity = self.integrity.latest(auto=True)
        result = integrity.get("result") or {}
        freshness = self.tick_freshness() if self.collector_alive() else None
        collector_card = health.collector(self.collector_alive(), read_json(collector.STATUS), clock, now,
                                          freshness=freshness, signed_in=signed)
        if freshness and freshness["quiet"]:
            collector_card["quiet"] = [[name, int(seconds)] for name, seconds in freshness["quiet"][:30]]
        identity = {"build": perf.BUILD, "on_disk": None, "pid": perf.IDENTITY["pid"],
                    "started": perf.IDENTITY["started"]}
        components = {
            "auth": health.auth(auth_state, clock, now, managed=self.page_sign_in),
            "collector": collector_card,
            "history": health.history(self.history_alive(), read_json(ROOT / "runtime/history_status.json"),
                                      clock, now, coverage=result.get("history"), signed_in=signed),
            "nse": health.nse(self.server.nightly.status(), last_pipeline_runs(), clock, now,
                              coverage=result.get("nse")),
            "engine": health.engine(self.engine_status(), self.calculations(), clock, now, coverage=result.get("nse")),
            "server": health.server(True, identity, self.perf_rows()),
        }
        if auth_state.get("login_url"):
            components["auth"]["login_url"] = auth_state["login_url"]
        components["history"]["rerun_pending"] = self.history_rerun.is_set()
        return {
            "session": {"pid": perf.IDENTITY["pid"], "build": perf.BUILD, "mode": self.mode,
                        "started": perf.IDENTITY["started"], "stopping": self.stopping,
                        "page_sign_in": self.page_sign_in, "pending_start_all": self.pending_start_all,
                        "start_all_running": self.start_all_thread is not None and self.start_all_thread.is_alive()},
            "clock": clock,
            "components": components,
            "integrity": {"state": result.get("state"), "ran_at": result.get("ran_at"),
                          "running": integrity.get("running"), "error": integrity.get("error")},
            "activity": list(self.activity)[-12:],
        }

    def diagnostics(self):
        import importlib.metadata as metadata
        import threading
        versions = {}
        for name in ("duckdb", "requests", "websockets", "numpy", "pandas", "xlrd", "tzdata"):
            try:
                versions[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                versions[name] = "missing"
        database = collector.DB
        wal = database.with_name(database.name + ".wal")
        return {
            "identity": {**perf.IDENTITY, "on_disk": perf.source_build(), "mode": self.mode},
            "packages": versions,
            "database": {"path": str(database), "bytes": database.stat().st_size if database.exists() else None,
                         "wal_bytes": wal.stat().st_size if wal.exists() else 0},
            "threads": sorted(thread.name for thread in threading.enumerate()),
            "admission": ADMISSION.state(),
            "live_minutes": LIVE.state(),
            "performance": self.perf_rows(),
            "collector_status": {k: v for k, v in read_json(collector.STATUS).items() if k != "missing_mappings"},
            "history_status": read_json(ROOT / "runtime/history_status.json"),
            "nse_last_lines": self.server.nightly.status().get("lines", [])[-8:],
            "activity": list(self.activity),
        }

    # ---- HTTP (called from web/server.py for /api/control/*) -----------------------------------
    GETS = {"/api/control/status": "status", "/api/control/diagnostics": "diagnostics"}

    def handle(self, handler, method, url):
        path = url.path
        try:
            if method == "GET":
                if path == "/api/control/integrity":
                    handler.json(200, self.integrity.latest(auto=False))
                    return
                name = self.GETS.get(path)
                if name is None:
                    handler.json(404, {"error": "Unknown control address."})
                    return
                handler.json(200, getattr(self, name)())
                return
            body = self._body(handler)
            actions = {
                "/api/control/auth": lambda: self.sign_in_from_page(body.get("api_key"), body.get("api_secret")),
                "/api/control/collector/start": self.start_collector,
                "/api/control/collector/stop": self.stop_collector,
                "/api/control/history/sync": self.sync_history,
                "/api/control/history/stop": self.stop_history,
                "/api/control/nse/update": self.update_nse,
                "/api/control/engine/run": self.run_engine,
                "/api/control/integrity/run": lambda: {"message": "Integrity check started." if self.integrity.start()
                                                       else "An integrity check is already running."},
                "/api/control/start-all": self.start_all,
                "/api/control/shutdown": lambda: self.request_shutdown(str(body.get("reason") or "Stop All")[:60]),
            }
            action = actions.get(path)
            if action is None:
                handler.json(404, {"error": "Unknown control address."})
                return
            handler.json(200, {"ok": True, **(action() or {})})
        except ControlError as exc:
            handler.json(409, {"error": str(exc)})
        except ValueError as exc:
            handler.json(400, {"error": str(exc)})
        except Exception as exc:
            print(f"Control request {path} failed ({type(exc).__name__}).", flush=True)
            handler.json(500, {"error": f"The control request failed ({type(exc).__name__})."})

    @staticmethod
    def _body(handler):
        length = int(handler.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        if not 0 < length <= 4096:
            raise ValueError("Invalid request length.")
        handler.connection.settimeout(10)
        body = json.loads(handler.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("Invalid control request.")
        return body
