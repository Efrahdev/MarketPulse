"""The Market Pulse Control Centre: http://127.0.0.1:8767/

A small separate process that never opens the database. It
- starts the session process (the only database owner) hidden in the background, and stops it gracefully;
- shows the health each part reports from inside the session (control/services.py), and, when the session
  is not running, the last state each part left in runtime/ (clearly marked "last known");
- refuses to start a second copy of anything: the session and this Control Centre each hold an OS lock
  (instance.py), the database allows one writer, and every start first checks what is already running.

Run by the launchers in the project root (01 to 04, through scripts/control.py). Started with pythonw it has
no window; it writes runtime/logs/control_centre.log. It keeps running until 04 - STOP MARKET PULSE.
"""
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic, perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from market_pulse.control import clock as market  # noqa: E402
from market_pulse.control import files, health  # noqa: E402
from market_pulse.control.instance import (CONTROL_PORT, IST, KITE_CALLBACK_PORT, LOGS, SESSION_PORT,  # noqa: E402
                                           STOP_FLAG, control_lock, port_listening, session_lock)
from market_pulse.perf import source_build  # noqa: E402  (stdlib only)

STATIC = Path(__file__).with_name("static")
PAGES = {"/": ("index.html", "text/html"), "/control.js": ("control.js", "text/javascript"),
         "/control.css": ("control.css", "text/css")}
SESSION = f"http://127.0.0.1:{SESSION_PORT}"
START_TIMEOUT = 180      # opening a 3 GB database and the first warm-up can take a while on a cold disk
STOP_TIMEOUT = 420       # saving minutes, finishing a history request, CHECKPOINT and the day's backup
FORWARD = {               # Control Centre button -> session control address
    "auth": "/api/control/auth",
    "collector_start": "/api/control/collector/start", "collector_stop": "/api/control/collector/stop",
    "history_sync": "/api/control/history/sync", "history_stop": "/api/control/history/stop",
    "nse_update": "/api/control/nse/update", "engine_run": "/api/control/engine/run",
    "integrity_run": "/api/control/integrity/run",
}
STARTED = datetime.now(IST)


def now():
    return datetime.now(IST)


# ---- talking to the session ----------------------------------------------------------------------
def session_call(path, body=None, timeout=4.0):
    """(status code, parsed JSON or None, milliseconds). Status 0 when nothing answered."""
    data = None if body is None else json.dumps(body).encode()
    request = Request(SESSION + path, data=data, method="GET" if body is None else "POST",
                      headers={"Content-Type": "application/json", "Origin": SESSION})
    started = perf_counter()
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read()
            code = response.status
    except HTTPError as exc:
        payload, code = exc.read(), exc.code
    except (URLError, OSError, ValueError):
        return 0, None, None
    try:
        parsed = json.loads(payload) if payload else {}
    except ValueError:
        parsed = None
    return code, parsed, (perf_counter() - started) * 1000


def python_for_session():
    """The project's .venv python.exe (never pythonw: the session writes its console output to a log)."""
    venv = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv.exists():
        return str(venv)
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    return str(executable)


_DISK = [0.0, None]


def disk_build():
    """Build id of the files on disk now (hashing every source file: kept for 15 s)."""
    if _DISK[1] is None or monotonic() - _DISK[0] > 15:
        _DISK[:] = [monotonic(), source_build()]
    return _DISK[1]


def session_log_path():
    return LOGS / f"session_{now():%Y%m%d}.log"


class Supervisor:
    def __init__(self):
        self.lock = Lock()
        self.job = None            # the start or stop job shown on the page
        self.process = None        # the session we started (subprocess.Popen), if any
        self.started_at = None
        self.stop_requested_at = None

    # ---- what is running -------------------------------------------------------------------------
    def session_state(self):
        """What is running on the session side, from the OS lock, the port and the session's own answer.
        The session's full status rides along (key "remote") so the page needs one call, not two."""
        lock = session_lock()
        held = lock.held_elsewhere()
        info = lock.info() if held else {}
        listening = port_listening(SESSION_PORT)
        code, remote, probe = session_call("/api/control/status", timeout=4) if listening else (0, None, None)
        identity = None
        if code == 200 and isinstance(remote, dict) and "session" in remote:
            identity = remote["session"]
        elif code == 404:  # a Market Pulse without the Control Centre API (an older build) or another server
            legacy_code, legacy, _ = session_call("/api/build", timeout=3)
            if legacy_code == 200 and isinstance(legacy, dict) and "build" in legacy:
                identity = {**legacy, "legacy": True}
            remote = None
        else:
            remote = None
        answering = identity is not None
        if answering and identity.get("legacy"):
            state = "running_legacy"
        elif answering:
            state = "stopping" if (identity.get("stopping") or self.stop_requested_at) else "running"
        elif held:
            if self.stop_requested_at:
                state = "stopping"
            elif self.started_at and monotonic() - self.started_at < START_TIMEOUT:
                state = "starting"
            else:
                state = "unresponsive"
        elif listening:
            state = "port_busy"            # something that is not Market Pulse holds port 8766
        else:
            state = "stopped"
        ours = self.process is not None and self.process.poll() is None
        return {"state": state, "answering": answering, "lock_held": held, "port_open": listening,
                "probe_ms": round(probe, 1) if probe is not None else None,
                "pid": (identity or {}).get("pid") or info.get("pid"),
                "mode": (identity or {}).get("mode") or info.get("mode")
                or ("console (older build)" if state == "running_legacy" else None),
                "build": (identity or {}).get("build"), "build_on_disk": disk_build(),
                "since": info.get("since_ist") or (identity or {}).get("started"),
                "started_by_control_centre": ours, "exit": files.read_json(files.EXIT_FILE) or None,
                "remote": remote}

    # ---- jobs (start and stop run one at a time) --------------------------------------------------
    def begin(self, name, target, *args):
        with self.lock:
            if self.job and not self.job.get("finished"):
                raise RuntimeError(f"Busy: {self.job['title']} is still running.")
            self.job = {"name": name, "title": {"start_all": "Start all systems", "server_start": "Start the dashboard server",
                                                "stop_all": "Stop all systems"}[name],
                        "started": now().isoformat(timespec="seconds"), "finished": None, "ok": None, "steps": []}
            job = self.job
        Thread(target=self._run_job, args=(job, target, *args), name=f"job-{name}", daemon=True).start()
        return job

    def _run_job(self, job, target, *args):
        try:
            ok = target(job, *args)
        except Exception as exc:
            self.step(job, f"Stopped unexpectedly ({type(exc).__name__})", "failed")
            ok = False
        job["ok"] = bool(ok)
        job["finished"] = now().isoformat(timespec="seconds")

    @staticmethod
    def step(job, text, state="running"):
        if job["steps"] and job["steps"][-1]["state"] == "running":
            job["steps"][-1]["state"] = "done" if state != "failed" else "failed"
        job["steps"].append({"text": text, "state": state, "at": now().isoformat(timespec="seconds")})

    @staticmethod
    def settle(job, state="done", text=None):
        if job["steps"]:
            job["steps"][-1]["state"] = state
            if text:
                job["steps"][-1]["text"] = text

    def ensure_session(self, job):
        current = self.session_state()
        if current["state"] == "running":
            self.step(job, f"Dashboard server already running (process {current['pid']}); not starting another", "done")
            return True
        if current["state"] == "running_legacy":
            self.step(job, "An older Market Pulse started from a console window is running. Close it with Ctrl+C "
                           "in its window (it saves first), then press Start again.", "failed")
            return False
        if current["state"] == "port_busy":
            self.step(job, f"Another program is using port {SESSION_PORT}. Close it, then press Start again.", "failed")
            return False
        if current["state"] in {"starting", "stopping", "unresponsive"} or current["lock_held"]:
            self.step(job, "Market Pulse is already starting or stopping; waiting for it", "running")
        else:
            self.step(job, "Starting the dashboard server (opens the database)")
            self.spawn()
        deadline = monotonic() + START_TIMEOUT
        while monotonic() < deadline:
            state = self.session_state()
            if state["state"] == "running":
                self.settle(job, "done", f"Dashboard server running (process {state['pid']})")
                return True
            if self.process is not None and self.process.poll() is not None and not state["lock_held"]:
                last = [line for line in files.tail(session_log_path(), 6) if line.strip()]
                self.settle(job, "failed", "The dashboard server stopped while starting: "
                            + (last[-1] if last else f"exit code {self.process.returncode}"))
                return False
            sleep(1)
        self.settle(job, "failed", f"The dashboard server did not answer within {START_TIMEOUT // 60} minutes. "
                                   "See System Diagnostics (session log).")
        return False

    def spawn(self):
        LOGS.mkdir(parents=True, exist_ok=True)
        log = open(session_log_path(), "ab")
        log.write(f"\n==== {now():%Y-%m-%d %H:%M:%S} IST: started by the Control Centre ====\n".encode())
        log.flush()
        command = [python_for_session(), "-I", "-u", str(ROOT / "src/market_pulse/session.py"), "--managed", "--no-browser"]
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        self.process = subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)
        log.close()
        self.started_at = monotonic()
        self.stop_requested_at = None

    def job_start(self, job, everything):
        if not self.ensure_session(job):
            return False
        if not everything:
            return True
        self.step(job, "Starting every part that applies now")
        code, reply, _ = session_call("/api/control/start-all", {}, timeout=10)
        if code != 200:
            self.settle(job, "failed", (reply or {}).get("error") or "The session did not accept Start All.")
            return False
        if (reply or {}).get("needs_sign_in"):
            self.settle(job, "waiting", "Sign in to Kite (Zerodha Authentication): the collector, history, NSE "
                                         "update and engine start by themselves once Kite accepts the login.")
            job["needs_sign_in"] = True
        else:
            self.settle(job, "done", reply.get("message") or "Started")
        return True

    def job_stop(self, job):
        state = self.session_state()
        if state["state"] == "stopped":
            self.step(job, "Market Pulse is not running", "done")
            return True
        if state["state"] == "running_legacy":
            self.step(job, "This is an older copy started from a console window: click its window and press "
                           "Ctrl+C (it saves its candles first).", "failed")
            return False
        self.step(job, "Asking Market Pulse to stop gracefully")
        pid = state["pid"]
        code, reply, _ = session_call("/api/control/shutdown", {"reason": "Stop All"}, timeout=10)
        if code != 200:
            self.settle(job, "failed", (reply or {}).get("error") or (
                f"The session refused (HTTP {code})." if code else
                "Market Pulse is not answering, so it cannot be asked to stop. If System Diagnostics shows it is "
                "stuck, use Force stop (minutes not yet saved are refilled by Kite history)."))
            return False
        self.stop_requested_at = monotonic()
        self.settle(job, "done", (reply or {}).get("message") or "Stop requested")
        self.step(job, "Saving live minutes, stopping history and closing the database")
        deadline = monotonic() + STOP_TIMEOUT
        while monotonic() < deadline:
            if not session_lock().held_elsewhere() and not port_listening(SESSION_PORT):
                break
            last = [line for line in files.tail(session_log_path(), 3) if line.strip()]
            if last:
                job["steps"][-1]["detail"] = last[-1][:160]
            sleep(1)
        else:
            self.settle(job, "failed", "Market Pulse did not finish closing in 7 minutes. Use Force stop only if "
                                       "System Diagnostics shows it is stuck.")
            return False
        exit_info = files.read_json(files.EXIT_FILE)
        if exit_info.get("pid") == pid and exit_info.get("clean"):
            parts = ["Stopped cleanly"]
            if exit_info.get("collection_saved"):
                parts.append("live minutes saved")
            if exit_info.get("backup"):
                parts.append("backup: " + Path(str(exit_info["backup"])).name)
            self.settle(job, "done", "; ".join(parts) + ".")
        else:
            self.settle(job, "done", "Stopped.")
        self.process = None
        self.stop_requested_at = self.started_at = None
        return True

    def force_stop(self):
        state = self.session_state()
        pid = state.get("pid")
        if not pid or state["state"] in {"stopped", "running_legacy", "port_busy"}:
            raise RuntimeError("There is no Market Pulse session this Control Centre can force to stop.")
        try:
            os.kill(int(pid), signal.SIGTERM)  # Windows: TerminateProcess
        except OSError as exc:
            raise RuntimeError(f"Windows refused to stop process {pid} ({type(exc).__name__}).") from None
        return {"message": f"Process {pid} was stopped. Minutes not yet saved are refilled by Kite history."}

    # ---- the page's view ---------------------------------------------------------------------------
    def state(self):
        session = self.session_state()
        remote = session.pop("remote")
        clock = market.market_clock()
        components = (remote or {}).get("components") or self.last_known(clock)
        if remote:
            server = components["server"]
            if session["probe_ms"] is not None:
                server.setdefault("facts", []).append(["Reply to this check", f"{session['probe_ms']:.0f} ms"])
                if session["probe_ms"] > 2000:
                    server["data"] = {"state": "warn", "label": f"Slow to answer ({session['probe_ms'] / 1000:.1f} s)"}
            if session["build"] and session["build_on_disk"] and session["build"] != session["build_on_disk"]:
                server["data"] = {"state": "warn", "label": "Running an older build than the files on disk"}
                server["recovery"] = "Stop All, then START ALL to use the newest code."
                server["facts"].append(["Files on disk", session["build_on_disk"]])
            server["overall"] = health.overall(server["process"]["state"], server["data"]["state"])
        elif session["state"] in {"starting", "stopping", "unresponsive", "running_legacy", "port_busy"}:
            components["server"] = self.server_card(session)
        return {"now_ist": now().isoformat(timespec="seconds"), "clock": (remote or {}).get("clock") or clock,
                "supervisor": {"pid": os.getpid(), "started": STARTED.isoformat(timespec="seconds")},
                "session": session, "remote_session": (remote or {}).get("session"),
                "components": components, "integrity": (remote or {}).get("integrity"),
                "activity": (remote or {}).get("activity") or [], "job": self.job,
                "live": remote is not None}

    @staticmethod
    def server_card(session):
        state = session["state"]
        if state == "starting":
            return health.component("starting", "Starting (opening the database)", "na", "Not answering yet",
                                    actions={"start": False, "open": False})
        if state == "stopping":
            return health.component("waiting", "Stopping gracefully", "na", "Saving and closing",
                                    actions={"start": False, "open": False})
        if state == "running_legacy":
            return health.component("running", "Older copy running (started from a console window)", "warn",
                                    "It has no Control Centre connection: close it with Ctrl+C in its window",
                                    actions={"start": False, "open": True},
                                    facts=[["Process", str(session.get("pid"))], ["Build", str(session.get("build"))]],
                                    recovery="Ctrl+C in its console window saves and closes it; then START ALL.")
        if state == "port_busy":
            return health.component("error", f"Port {SESSION_PORT} is used by another program", "na",
                                    "Market Pulse cannot start until it is free", actions={"start": False, "open": False})
        return health.component("error", "Not answering", "error", "The process holds the database but does not reply",
                                actions={"start": False, "open": False},
                                recovery="Wait a minute; if it stays like this use Stop All, then Force stop.")

    def last_known(self, clock):
        """Cards when the session is not running: the state each part left behind, marked as such."""
        moment = now()
        nightly = files.read_json(files.NIGHTLY_STATUS)
        nightly["running"] = False
        cards = {
            "auth": health.auth({"stage": "not_signed_in"}, clock, moment),
            "collector": health.collector(False, files.read_json(files.COLLECTOR_STATUS), clock, moment),
            "history": health.history(False, files.read_json(files.HISTORY_STATUS), clock, moment),
            "nse": health.nse(nightly, files.last_pipeline_runs(), clock, moment),
            "engine": health.engine(None, None, clock, moment),
            "server": health.server(False, None),
        }
        cards["engine"]["data"]["label"] = "Starts with the dashboard server"
        for name, card in cards.items():
            card["actions"] = {key: False for key in card.get("actions", {})}
            if name != "server":
                card["last_known"] = True
        cards["server"]["actions"] = {"start": True, "open": False}
        return cards

    def diagnostics(self):
        session = self.session_state()
        session.pop("remote", None)
        remote = None
        if session["state"] == "running":
            code, remote, _ = session_call("/api/control/diagnostics", timeout=8)
            remote = remote if code == 200 else None
        database = ROOT / "data" / "database" / "market_pulse.duckdb"
        wal = database.with_name(database.name + ".wal")
        usage = shutil.disk_usage(ROOT)
        venv = ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
        backups = sorted((ROOT / "data" / "backups").glob("market_pulse_*.duckdb")) if (ROOT / "data/backups").exists() else []
        def stamp(path):
            try:
                return datetime.fromtimestamp(path.stat().st_mtime, IST).isoformat(timespec="seconds")
            except OSError:
                return None
        return {
            "generated_ist": now().isoformat(timespec="seconds"),
            "control_centre": {"pid": os.getpid(), "started": STARTED.isoformat(timespec="seconds"),
                               "python": platform.python_version(), "executable": sys.executable},
            "project": {"root": str(ROOT), "build_on_disk": disk_build(),
                        "venv_python": (venv / ("python.exe" if os.name == "nt" else "python")).exists(),
                        "venv_pythonw": (venv / "pythonw.exe").exists() if os.name == "nt" else None},
            "session": session,
            "ports": {str(port): port_listening(port) for port in (KITE_CALLBACK_PORT, SESSION_PORT, CONTROL_PORT)},
            "disk": {"free_gb": round(usage.free / 1e9, 1), "total_gb": round(usage.total / 1e9, 1)},
            "database": {"path": str(database), "gb": round(database.stat().st_size / 1e9, 2) if database.exists() else None,
                         "wal_mb": round(wal.stat().st_size / 1e6, 1) if wal.exists() else 0.0},
            "backups": [{"name": item.name, "gb": round(item.stat().st_size / 1e9, 2)} for item in backups[-2:]],
            "stop_flag": STOP_FLAG.exists(),
            "status_files": {name: stamp(path) for name, path in (
                ("collector_status.json", files.COLLECTOR_STATUS), ("history_status.json", files.HISTORY_STATUS),
                ("nse/nightly_status.json", files.NIGHTLY_STATUS), ("session_exit.json", files.EXIT_FILE))},
            "calendar_warnings": market.market_clock()["warnings"],
            "session_log": {"path": str(session_log_path()), "tail": files.tail(session_log_path(), 40)},
            "remote": remote,
        }


# ---- HTTP ----------------------------------------------------------------------------------------
def make_handler(supervisor):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # requests can carry the Kite key and secret: never logged

        def send(self, code, kind, body, cache="no-store"):
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                             "img-src 'self' data:; style-src 'self'")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass

        def json(self, code, payload):
            self.send(code, "application/json", json.dumps(payload, default=str).encode())

        def local(self):
            return self.headers.get("Host") in {f"127.0.0.1:{CONTROL_PORT}", f"localhost:{CONTROL_PORT}"}

        def do_GET(self):
            if not self.local():
                self.json(403, {"error": "The Control Centre is available on this computer only."})
                return
            path = urlsplit(self.path).path
            if path in PAGES:
                name, kind = PAGES[path]
                self.send(200, kind, (STATIC / name).read_bytes(), cache="no-cache")
                return
            if path == "/api/state":
                self.json(200, supervisor.state())
            elif path == "/api/integrity":
                code, reply, _ = session_call("/api/control/integrity", timeout=5)
                self.json(200 if code == 200 else 503,
                          reply if code == 200 else {"error": "Start the dashboard server to check data integrity."})
            elif path == "/api/diagnostics":
                self.json(200, supervisor.diagnostics())
            else:
                self.json(404, {"error": "Not found."})

        def do_POST(self):
            host = self.headers.get("Host")
            if not self.local() or self.headers.get("Origin") != "http://" + host:
                self.json(403, {"error": "Use the Control Centre page on this computer."})
                return
            path = urlsplit(self.path).path
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= 4096:
                    raise ValueError
                self.connection.settimeout(10)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, TimeoutError):
                self.json(400, {"error": "Invalid request."})
                return
            name = path.removeprefix("/api/action/")
            try:
                if name in {"start_all", "server_start"}:
                    job = supervisor.begin(name, supervisor.job_start, name == "start_all")
                    self.json(200, {"ok": True, "job": job})
                elif name == "stop_all":
                    self.json(200, {"ok": True, "job": supervisor.begin(name, supervisor.job_stop)})
                elif name == "force_stop":
                    self.json(200, {"ok": True, **supervisor.force_stop()})
                elif name == "quit":
                    if supervisor.job and not supervisor.job.get("finished"):
                        raise RuntimeError("Wait for the current job to finish.")
                    self.json(200, {"ok": True, "message": "Control Centre closing."})
                    Thread(target=self.server.shutdown, daemon=True).start()
                elif name in FORWARD:
                    code, reply, _ = session_call(FORWARD[name], body, timeout=15)
                    if code == 0:
                        self.json(503, {"error": "The dashboard server is not running. Press START ALL SYSTEMS."})
                    else:
                        self.json(code, reply or {})
                else:
                    self.json(404, {"error": "Unknown action."})
            except RuntimeError as exc:
                self.json(409, {"error": str(exc)})

    return Handler


class ControlServer(ThreadingHTTPServer):
    daemon_threads = True
    # Linux: rebind at once after a restart. Windows: never (there it would let two servers share the port).
    allow_reuse_address = os.name != "nt"


def main():
    if sys.stdout is None or sys.stderr is None or not sys.stdout.isatty():  # pythonw / background: log file
        LOGS.mkdir(parents=True, exist_ok=True)
        stream = open(LOGS / "control_centre.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = stream
    lock = control_lock()
    if not lock.acquire(port=CONTROL_PORT):
        print(f"The Control Centre is already running (process {lock.info().get('pid', '?')}).", flush=True)
        return 0
    with lock:
        try:
            server = ControlServer(("127.0.0.1", CONTROL_PORT), make_handler(Supervisor()))
        except OSError:
            print(f"Port {CONTROL_PORT} is used by another program, so the Control Centre cannot start.", flush=True)
            return 3
        print(f"{now():%Y-%m-%d %H:%M:%S} Control Centre http://127.0.0.1:{CONTROL_PORT}/ (process {os.getpid()})",
              flush=True)
        with server:
            server.serve_forever(poll_interval=0.5)
        print(f"{now():%Y-%m-%d %H:%M:%S} Control Centre closed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
