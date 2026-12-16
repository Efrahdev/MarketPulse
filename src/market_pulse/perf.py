"""Build identity and light, always-on timing (Phase 0 of the latency plan).

Build identity: every reply carries the build id of the code this process loaded, so the
launcher and open pages can tell when the running server is older than the files on disk.

Timing: each API request keeps a small per-thread timer. Code marks where time goes
(wait = queue or lock, sql = DuckDB execute and fetch, json = serialising); the rest is
Python work ("py"). Background work (collector flushes, history writes, chart builds) and a
scheduler-lag probe record into the same place. Results go to an in-memory ring per kind
(served by /api/perf) and, once started by the server, to runtime/performance/*.jsonl.
"""
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
from threading import Lock, Thread, active_count, local
import time

SOURCE = Path(__file__).resolve().parent  # src/market_pulse
ROOT = SOURCE.parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
API_VERSION = 2  # /api/bars reply format; bump when the browser and server must change together
_SUFFIXES = {".py", ".js", ".css", ".html", ".sql", ".json"}


def source_build(root=SOURCE):
    """A short hash of the code and page files under src/market_pulse, as they are on disk now."""
    digest = hashlib.sha256()
    files = sorted(path for path in root.rglob("*")
                   if path.is_file() and path.suffix in _SUFFIXES and "__pycache__" not in path.parts)
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:12]


def _git_dir(root):
    """The repository's git folder (a worktree's .git file names it), or None."""
    dot = root / ".git"
    if dot.is_file():
        text = dot.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            folder = Path(text[7:].strip())
            return folder if folder.is_absolute() else (root / folder).resolve()
        return None
    return dot if dot.is_dir() else None


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no console flash when the app has none


def _git_binary():
    found = shutil.which("git")
    if found:
        return found
    for candidate in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if Path(candidate).is_file():
            return candidate
    return None


def git_identity(root=ROOT):
    """Which commit the running code came from, read once at start (the build id above is a hash of the files on
    disk, which differs between Windows and Linux line endings; the commit does not).

    commit and branch are read from the .git folder itself, so they work without Git on PATH. `modified` (tracked
    files under src/ or config/ differ from the commit) and `release` (a tag on this commit) need the git program;
    they are None when it cannot be run. Never raises."""
    found = {"commit": None, "branch": None, "modified": None, "release": None}
    try:
        folder = _git_dir(root)
        if folder is None:
            return found
        common = folder
        if (folder / "commondir").is_file():  # a linked worktree keeps refs in the main repository
            common = (folder / (folder / "commondir").read_text(encoding="utf-8").strip()).resolve()
        head = (folder / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head[4:].strip()
            found["branch"] = ref.removeprefix("refs/heads/")
            loose = common / ref
            if loose.is_file():
                found["commit"] = loose.read_text(encoding="utf-8").strip()
            elif (common / "packed-refs").is_file():
                for line in (common / "packed-refs").read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        found["commit"] = line.split(" ", 1)[0]
                        break
        else:
            found["commit"] = head
    except OSError:
        return found
    git = _git_binary()
    if git and found["commit"]:
        try:
            status = subprocess.run([git, "-C", str(root), "status", "--porcelain", "--untracked-files=no", "--",
                                     "src", "config"], capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
            if status.returncode == 0:
                found["modified"] = bool(status.stdout.strip())
            tags = subprocess.run([git, "-C", str(root), "tag", "--points-at", "HEAD"],
                                  capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW)
            if tags.returncode == 0:
                found["release"] = ", ".join(sorted(tags.stdout.split())) or None
        except (OSError, subprocess.SubprocessError):
            pass
    return found


def _gil_enabled():
    check = getattr(sys, "_is_gil_enabled", None)
    return True if check is None else bool(check())


BUILD = source_build()
# /api/build reports the files' hash without reading them on the request thread: hashing every file needs the GIL
# once per file, and under six cold chart builds that took up to 4 s and held /api/build over 5 s (16 Dec 2026).
# The answer is at most ON_DISK_TTL seconds old plus one hash; a stale answer starts one refresh in the background.
ON_DISK_TTL = 10.0
_on_disk = {"value": BUILD, "read_at": time.monotonic(), "thread": None}
_on_disk_lock = Lock()


def on_disk_build():
    """(hash of the source files, seconds since it was read). Never hashes on the caller's thread."""
    with _on_disk_lock:
        age = time.monotonic() - _on_disk["read_at"]
        running = _on_disk["thread"] is not None and _on_disk["thread"].is_alive()
        if age > ON_DISK_TTL and not running:
            def refresh():
                value = source_build()
                with _on_disk_lock:
                    _on_disk.update(value=value, read_at=time.monotonic())
            _on_disk["thread"] = Thread(target=refresh, name="build-on-disk", daemon=True)
            _on_disk["thread"].start()
        return _on_disk["value"], age
STARTED = datetime.now(IST)
IDENTITY = {
    "build": BUILD,
    "api": API_VERSION,
    "started": STARTED.isoformat(timespec="seconds"),
    "pid": os.getpid(),
    "python": platform.python_version(),
    "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
    "gil_enabled": _gil_enabled(),
    "executable": sys.executable,
    "source": str(SOURCE),
    **git_identity(),
}

# ---- per-request timer ---------------------------------------------------------------------
_local = local()


class Timer:
    __slots__ = ("start", "stages", "extra")

    def __init__(self):
        self.start = time.perf_counter()
        self.stages = defaultdict(float)
        self.extra = {}

    def elapsed(self):
        return time.perf_counter() - self.start

    def header(self):
        """Server-Timing value: each stage plus py (the rest) and total, in milliseconds."""
        total = self.elapsed()
        parts = [f"{name};dur={seconds * 1000:.2f}" for name, seconds in self.stages.items()]
        parts.append(f"py;dur={max(0.0, total - sum(self.stages.values())) * 1000:.2f}")
        parts.append(f"total;dur={total * 1000:.2f}")
        return ", ".join(parts)


def begin():
    timer = _local.timer = Timer()
    return timer


def current():
    return getattr(_local, "timer", None)


def end():
    _local.timer = None


def note(key, value):
    """Attach a small fact (cache hit, reply kind) to the current request, if there is one."""
    timer = current()
    if timer is not None:
        timer.extra[key] = value


@contextmanager
def stage(name):
    timer = current()
    if timer is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        timer.stages[name] += time.perf_counter() - started


class TimedCursor:
    """Wraps a DuckDB cursor so execute and fetch time count as 'sql' for the current request."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, *args, **kwargs):
        with stage("sql"):
            self._cursor.execute(*args, **kwargs)
        return self

    def executemany(self, *args, **kwargs):
        with stage("sql"):
            self._cursor.executemany(*args, **kwargs)
        return self

    def fetchall(self):
        with stage("sql"):
            return self._cursor.fetchall()

    def fetchone(self):
        with stage("sql"):
            return self._cursor.fetchone()

    def fetchmany(self, *args):
        with stage("sql"):
            return self._cursor.fetchmany(*args)

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._cursor.close()
        return False


# ---- process memory (no extra packages) --------------------------------------------------------
def memory_bytes():
    """Working set and private bytes of this process, or None where unavailable."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                            ("PrivateUsage", ctypes.c_size_t)]

            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            if kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
                return {"working_set": counters.WorkingSetSize, "private": counters.PrivateUsage}
            return None
        import resource
        return {"max_rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}
    except Exception:
        return None


def percentile(values, share):
    """Nearest-rank percentile of a sorted list."""
    if not values:
        return None
    index = max(0, min(len(values) - 1, int(-(-share * len(values) // 1)) - 1))
    return values[index]


# ---- recorder --------------------------------------------------------------------------------
class Recorder:
    """Keeps recent timing records per kind in memory; optionally appends them to daily files."""

    def __init__(self, size=5000):
        self.size = size
        self.lock = Lock()
        self.rings = defaultdict(lambda: deque(maxlen=self.size))
        self.pending = []
        self.folder = None
        self.thread = None
        self.lags = []
        self.samplers = []  # callables adding fields to the process sample (the database watch, session.py)

    def record(self, kind, name, seconds, stages=None, **extra):
        item = {"t": round(time.time(), 3), "k": kind, "n": name, "ms": round(seconds * 1000, 2)}
        if stages:
            item["st"] = {key: round(value * 1000, 2) for key, value in stages.items()}
        if extra:
            item["x"] = extra
        with self.lock:
            self.rings[kind].append(item)
            if self.folder is not None and len(self.pending) < 50000:
                self.pending.append(item)
        return item

    def request(self, name, status, size, timer, send_seconds):
        stages = dict(timer.stages)
        total = timer.elapsed()
        stages["py"] = max(0.0, total - send_seconds - sum(timer.stages.values()))
        stages["send"] = send_seconds
        return self.record("request", name, total, stages, status=status, bytes=size, **timer.extra)

    def items(self, kind=None, since=None):
        with self.lock:
            kinds = [kind] if kind else list(self.rings)
            rows = [item for k in kinds for item in self.rings.get(k, ())]
        if since is not None:
            rows = [item for item in rows if item["t"] >= since]
        return sorted(rows, key=lambda item: item["t"])

    def summary(self, since=None):
        """Count, p50, p95, p99 and max per (kind, name), plus p95 of each stage."""
        groups = defaultdict(list)
        for item in self.items(since=since):
            groups[item["k"], item["n"]].append(item)
        result = []
        for (kind, name), rows in sorted(groups.items()):
            times = sorted(item["ms"] for item in rows)
            row = {"kind": kind, "name": name, "count": len(rows), "p50": percentile(times, .5),
                   "p95": percentile(times, .95), "p99": percentile(times, .99), "max": times[-1]}
            errors = sum(1 for item in rows if (item.get("x") or {}).get("status", 200) >= 400)
            if kind == "request":
                row["errors"] = errors
            stages = defaultdict(list)
            for item in rows:
                for key, value in (item.get("st") or {}).items():
                    stages[key].append(value)
            if stages:
                row["stage_p95"] = {key: percentile(sorted(values), .95) for key, values in stages.items()}
            result.append(row)
        return result

    # The probe sleeps 50 ms in a loop; any extra delay is time a ready Python thread waited to
    # run (other threads holding the interpreter, or the CPU being busy).
    def _probe(self):
        step = 0.05
        while True:
            started = time.perf_counter()
            time.sleep(step)
            lag = time.perf_counter() - started - step
            with self.lock:
                self.lags.append(max(0.0, lag))

    def _sample(self):
        with self.lock:
            lags, self.lags = sorted(self.lags), []
        extra = {"threads": active_count(), "gc": gc.get_count()}
        memory = memory_bytes()
        if memory:
            extra.update({key: round(value / 1048576, 1) for key, value in memory.items()})
        for sampler in list(self.samplers):
            try:
                extra.update(sampler() or {})
            except Exception:
                pass  # Timing must never break the app.
        if lags:
            extra.update({"lag_p50": round(percentile(lags, .5) * 1000, 2),
                          "lag_p95": round(percentile(lags, .95) * 1000, 2),
                          "lag_max": round(lags[-1] * 1000, 2)})
        self.record("process", "sample", 0.0, **extra)

    def _flush(self):
        with self.lock:
            pending, self.pending = self.pending, []
        if not pending or self.folder is None:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            day = datetime.now(IST).strftime("%Y%m%d")
            with (self.folder / f"timings_{day}.jsonl").open("a", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(item, separators=(",", ":")) + "\n" for item in pending))
        except OSError:
            pass  # Timing must never break the app.

    def start(self, folder):
        """Begin writing records to `folder` every 10 s and sampling the process."""
        if self.thread is not None:
            return
        self.folder = Path(folder)
        self.record("process", "start", 0.0, **IDENTITY)

        def run():
            while True:
                time.sleep(10)
                try:
                    self._sample()
                    self._flush()
                except Exception:
                    pass
        Thread(target=self._probe, name="perf-probe", daemon=True).start()
        self.thread = Thread(target=run, name="perf-writer", daemon=True)
        self.thread.start()

    def close(self):
        self._flush()


RECORDER = Recorder()
