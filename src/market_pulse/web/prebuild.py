"""Build today's dashboard products when the data moves, before a page asks (latency plan Phase 3, tracker item 9).

The dashboard page polls /api/version every few seconds and reloads its day when the version moves. This
thread watches the data's version. When it moves, it builds again the products a page asked for in the last
15 minutes (today's board, its first-paint overview, the scan, the strategy list) through the same shared cache
the requests use. Only when all of them are built is the new version shown to pages (`shown`): until then
/api/version, /api/meta and today's products keep answering with the last version whose products are ready.
So the page's reload is answered from memory and nothing is calculated while a request waits.

The hold is never longer than HOLD_SECONDS, and there is none while the builds fail, before the first build, or
when no dashboard page is open (no /api/version poll for 15 minutes): then pages see the data's own version and
a request builds what it needs, as before (it shares a build already running, web/shared_reads.py).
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
HOLD_SECONDS = 90  # longest a new version is kept from pages while its products are built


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
        self.failing = False  # the last check raised: show the data's own version
        self.behind_since = None  # when the data's version was first seen ahead of the built one (monotonic)
        self.held = 0  # answers that showed the built version instead of a newer one

    # ---- what pages ask for ----------------------------------------------------------------------
    def watching(self):
        with self.lock:
            self.seen = monotonic()

    def asked(self, path, args, now):
        """Remember a request for one of today's products (its query without the version it carried)."""
        day = (args.get("day") or args.get("date") or [str(now.date())])[0]
        if path not in PREBUILT or day != str(now.date()) or args.get("sym"):
            return
        query = tuple(sorted((k, tuple(v)) for k, v in args.items() if k != "revision"))
        with self.lock:
            self.wanted[path, query] = self.seen = monotonic()

    def shown(self, version):
        """The version pages are told about, given the data's own `version`: the last one whose products are
        built while a newer one is being built, for at most HOLD_SECONDS; otherwise `version` itself."""
        clock = monotonic()
        with self.lock:
            built = self.last
            if (built is None or version == built or self.failing or not self.wanted
                    or clock - self.seen > WATCH_SECONDS or built.split("|", 1)[0] != version.split("|", 1)[0]):
                if version == built:
                    self.behind_since = None
                return version
            if self.behind_since is None:
                self.behind_since = clock
            if clock - self.behind_since > HOLD_SECONDS:
                return version
            self.held += 1
            return built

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
                built = self.step()
                self.failing = False
                if not built and self.idle is not None:
                    self.idle()  # nothing of today's to build: file an earlier day (server.fill_days)
            except Exception as exc:  # never stop the thread; the request path still builds on demand
                self.failures += 1
                self.failing = True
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
        with self.lock:
            self.last = version
            self.behind_since = None
        self.builds += built
        return built
