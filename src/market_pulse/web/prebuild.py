"""Build today's dashboard products when the data moves, before a page asks (latency plan Phase 3).

The dashboard page polls /api/version every few seconds and reloads its day when the version moves. This
thread watches the same version. When it moves, it builds again the products a page asked for in the last
15 minutes (today's full board, the scan, the strategy list), through the same shared cache the requests
use, so the page's own request finds the reply ready, or joins the build already running.

Nothing is built while no dashboard page is open (no /api/version poll for 15 minutes). A request never
waits for this thread: if a build is still running, the request shares it (web/shared_reads.py).
"""
from datetime import datetime
from threading import Event, Lock, Thread
from time import monotonic, perf_counter

from market_pulse.admission import ADMISSION
from market_pulse.connectors.kite import history
from market_pulse.perf import RECORDER
from market_pulse.revisions import REVISIONS

# Products worth building ahead: what the page reloads when the version moves.
PREBUILT = {"/api/day", "/api/scan", "/api/strategy"}
WATCH_SECONDS = 15 * 60
POLL_SECONDS = 2.0


class Prebuild:
    def __init__(self, build, version, clock=lambda: datetime.now(history.IST)):
        self.build = build  # (path, args, now, counters) -> bytes, through the shared reply cache
        self.version = version  # (now, counters) -> today's dashboard version
        self.clock = clock
        self.lock = Lock()
        self.wanted = {}  # (path, query without revision) -> last asked (monotonic)
        self.seen = 0.0
        self.stop_event = Event()
        self.thread = None
        self.last = None
        self.builds = 0
        self.failures = 0
        self.idle = None  # called when a check built nothing (set by the server)

    # ---- what pages ask for ----------------------------------------------------------------------
    def watching(self):
        with self.lock:
            self.seen = monotonic()

    def asked(self, path, args, now):
        """Remember a request for one of today's products (its query without the version it carried)."""
        day = (args.get("day") or args.get("date") or [str(now.date())])[0]
        if path not in PREBUILT or day != str(now.date()) or args.get("overview") == ["1"] or args.get("sym"):
            return
        query = tuple(sorted((k, tuple(v)) for k, v in args.items() if k != "revision"))
        with self.lock:
            self.wanted[path, query] = self.seen = monotonic()

    # ---- the thread ---------------------------------------------------------------------------------
    def start(self):
        if self.thread is None:
            self.thread = Thread(target=self._run, name="dashboard-prebuild", daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _run(self):
        while not self.stop_event.wait(POLL_SECONDS):
            try:
                if not self.step() and self.idle is not None:
                    self.idle()  # nothing of today's to build: file an earlier day (server.fill_days)
            except Exception as exc:  # never stop the thread; the request path still builds on demand
                self.failures += 1
                print(f"Dashboard pre-build failed ({type(exc).__name__}).", flush=True)

    def step(self):
        """One check: build again what pages asked for if the version moved. Returns the products built."""
        clock = monotonic()
        with self.lock:
            if clock - self.seen > WATCH_SECONDS:
                return 0
            wanted = [key for key, when in self.wanted.items() if clock - when <= WATCH_SECONDS]
        now = self.clock()
        counters = REVISIONS.frozen()  # before any build opens its read transaction
        version = self.version(now, counters)
        if version == self.last or not wanted:
            return 0
        built = 0
        for path, query in wanted:
            args = {k: list(v) for k, v in query}
            if path != "/api/strategy":
                args["revision"] = [version]
            started = perf_counter()
            # Below the user's requests: the build pauses between stocks while a request is computing.
            with ADMISSION.background("snapshot"):
                self.build(path, args, now, counters)
            RECORDER.record("prebuild", path, perf_counter() - started, version=version)
            built += 1
        # If the data moved while building, the next check builds again (the version will differ).
        self.last = version
        self.builds += built
        return built
