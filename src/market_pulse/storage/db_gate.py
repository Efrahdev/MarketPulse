"""The one DuckDB connection of a running Market Pulse, with every cursor it hands out tracked, so the process can
stop without touching a database that another thread is still reading.

DuckDB (2.0.1, measured 16 Dec 2026) refuses, instead of waiting, to close a connection while one of its cursors is
running a statement in another thread: `close()` raises ResourceInUseException ("connection is busy with another
call"). A CHECKPOINT on the parent is allowed meanwhile, and the statement keeps running to its end (a 27 s query
was not stopped by the refused close). `interrupt()` on the busy cursor ends its statement at once with an
InterruptException in the reading thread; an interrupt while the cursor is idle has no lasting effect.

So shutdown is `quiesce(timeout)` before the checkpoint and the close:
  1. new cursors are refused, except on the thread that called quiesce (the final checkpoint and backup);
  2. every open cursor is closed; one that refuses because it is busy is interrupted and tried again, until the
     deadline;
  3. a cursor still busy at the deadline is reported by the threads that used it (DatabaseBusy), and the caller
     then neither checkpoints nor closes: committed data is in the WAL and DuckDB replays it on the next start.
A closed cursor makes its owner's next statement fail; owners are background threads that are stopping anyway.
"""
from threading import Lock, current_thread
from time import monotonic, sleep

import duckdb


class DatabaseClosing(RuntimeError):
    """A thread asked for a cursor after shutdown began."""


class DatabaseBusy(RuntimeError):
    """Cursors were still running statements at the shutdown deadline."""

    def __init__(self, users):
        self.users = users
        super().__init__("database still in use by " + (", ".join(users) or "an unknown thread"))


def _busy(exc):
    return isinstance(exc, duckdb.Error) and "busy" in str(exc).lower()


class TrackedCursor:
    """A DuckDB cursor that records which thread last used it and leaves the gate's list when closed."""

    def __init__(self, raw, gate):
        self._raw, self._gate = raw, gate
        self.user = current_thread().name
        self.closed = False

    def execute(self, *args, **kwargs):
        self.user = current_thread().name
        return self._raw.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        self.user = current_thread().name
        return self._raw.executemany(*args, **kwargs)

    def sql(self, *args, **kwargs):
        self.user = current_thread().name
        return self._raw.sql(*args, **kwargs)

    def cursor(self):
        return self._gate.cursor()

    def close(self):
        if not self.closed:
            self._raw.close()
            self.closed = True
        self._gate._forget(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._raw, name)


class DatabaseGate:
    """Wraps the process's DuckDB connection: everything but cursor() and close() goes straight to it."""

    def __init__(self, raw):
        self._raw = raw
        self._lock = Lock()
        self._cursors = []
        self._closing = None  # the thread allowed new cursors once quiesce began
        self.report = None  # what quiesce did, over every call: closed, interrupted, seconds, busy
        self._done = {"closed": 0, "interrupted": set(), "seconds": 0.0}

    def cursor(self):
        with self._lock:
            if self._closing is not None and current_thread() is not self._closing:
                raise DatabaseClosing("Market Pulse is closing the database.")
            tracked = TrackedCursor(self._raw.cursor(), self)
            self._cursors.append(tracked)
            return tracked

    def _forget(self, tracked):
        with self._lock:
            if tracked in self._cursors:
                self._cursors.remove(tracked)

    def open_cursors(self):
        with self._lock:
            return len(self._cursors)

    def quiesce(self, timeout=20.0, poll=0.05):
        """Refuse new cursors from other threads, then close every open cursor, interrupting busy ones, within
        `timeout` seconds. Raises DatabaseBusy naming the threads whose cursors were still busy. May be called
        again (the web server quiesces before joining its request threads, the session before the checkpoint):
        the report adds up every call."""
        started = monotonic()
        with self._lock:
            self._closing = current_thread()
        interrupted = set()
        closed = 0
        while True:
            with self._lock:
                pending = list(self._cursors)
            for tracked in pending:
                try:
                    tracked.close()
                    closed += 1
                except duckdb.Error as exc:
                    if not _busy(exc):
                        tracked.closed = True  # already unusable (closed underneath): drop it
                        self._forget(tracked)
                        continue
                    try:
                        tracked._raw.interrupt()
                        interrupted.add(tracked.user)
                    except duckdb.Error:
                        pass
            with self._lock:
                left = list(self._cursors)
            if not left or monotonic() - started >= timeout:
                break
            sleep(poll)
        done = self._done
        done["closed"] += closed
        done["interrupted"] |= interrupted
        done["seconds"] += monotonic() - started
        busy = sorted({c.user for c in left})
        self.report = {"closed": done["closed"], "interrupted": sorted(done["interrupted"]),
                       "seconds": round(done["seconds"], 2), "busy": busy}
        if busy:
            raise DatabaseBusy(busy)
        return self.report

    def close(self, timeout=10.0, poll=0.05):
        """Close the connection itself. A statement still running on it (from a thread that used the connection,
        not a cursor) is interrupted and the close tried again, within `timeout` seconds."""
        started = monotonic()
        while True:
            try:
                self._raw.close()
                return
            except duckdb.Error as exc:
                if not _busy(exc):
                    raise
                if monotonic() - started >= timeout:
                    raise DatabaseBusy(["the connection itself"]) from None
                try:
                    self._raw.interrupt()
                except duckdb.Error:
                    pass
                sleep(poll)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._raw, name)
