"""One copy of each Market Pulse process, guaranteed by the operating system.

Each process holds an exclusive lock on runtime/locks/<name>.lock for as long as it lives. Windows (and
Linux) release the lock the moment the process ends, even after a crash or a forced stop, so a lock can
never go stale and no "remove this file" step is ever needed. Facts about the holder (process id, port,
build, start time) are written next to it in <name>.json for others to read; the .json alone proves
nothing, only the lock does.

DuckDB adds its own guarantee underneath: only one process can open data/database/market_pulse.duckdb
for writing. The session lock turns that into a clear message before the database is even touched.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "runtime"
LOCKS = RUNTIME / "locks"
LOGS = RUNTIME / "logs"
STOP_FLAG = RUNTIME / "stop_collection"
SESSION_PORT = 8766      # dashboard, chart and data API (the session process, the only database owner)
CONTROL_PORT = 8767      # the Control Centre (supervisor process; never opens the database)
KITE_CALLBACK_PORT = 8765  # registered Kite redirect: http://127.0.0.1:8765/kite/callback
IST = timezone(timedelta(hours=5, minutes=30))

if os.name == "nt":
    import msvcrt

    def _try_lock(handle):
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(handle):
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def _try_lock(handle):
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(handle):
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass


class InstanceLock:
    """Held for the whole life of the process; released by the OS when the process ends."""

    def __init__(self, name, folder=None):
        folder = Path(folder) if folder else LOCKS
        self.path = folder / f"{name}.lock"
        self.info_path = folder / f"{name}.json"
        self.handle = None

    def acquire(self, **info):
        """True if this process now holds the lock (and has written its facts), False if another does."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        if not _try_lock(handle):
            handle.close()
            return False
        self.handle = handle
        facts = {"pid": os.getpid(), "since_ist": datetime.now(IST).isoformat(timespec="seconds"), **info}
        temporary = self.info_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(facts, indent=2), encoding="utf-8")
        temporary.replace(self.info_path)
        return True

    def update(self, **info):
        """Add facts while holding the lock (for example the port once the server is listening)."""
        if self.handle is None:
            return
        facts = {**self.info(), **info}
        temporary = self.info_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(facts, indent=2), encoding="utf-8")
        temporary.replace(self.info_path)

    def release(self):
        if self.handle is not None:
            _unlock(self.handle)
            self.handle.close()
            self.handle = None

    def held_elsewhere(self):
        """True while some process holds the lock. A probe: it takes and drops the lock if it is free."""
        if self.handle is not None:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+b") as handle:
            if _try_lock(handle):
                _unlock(handle)
                return False
            return True

    def info(self):
        try:
            return json.loads(self.info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def port_listening(port, host="127.0.0.1", timeout=0.5):
    """True if something accepts connections on the port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def session_lock():
    return InstanceLock("session")


def control_lock():
    return InstanceLock("control_centre")
