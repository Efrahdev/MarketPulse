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

Every statement through the gate (a cursor's or the connection's own) also has its result read to the end before it
can sit idle (_Slot), and a watch thread discards any result left unread and records the write-ahead log size: an
unfinished result keeps a transaction open, and DuckDB then never checkpoints automatically (the slow OI view,
16 Dec 2026).
"""
import os
from threading import Event, Lock, RLock, Thread, current_thread
from time import monotonic, sleep

import duckdb


class DatabaseClosing(RuntimeError):
    """A thread asked for a cursor after shutdown began."""


class DatabaseBusy(RuntimeError):
    """Cursors were still running statements at the shutdown deadline."""

    def __init__(self, users):
        self.users = users
        super().__init__("database still in use by " + (", ".join(users) or "an unknown thread"))


class ResultAbandoned(RuntimeError):
    """A statement's rows were left unread so long that the watch discarded them (see _Slot)."""


def _busy(exc):
    return isinstance(exc, duckdb.Error) and "busy" in str(exc).lower()


# Methods that read a result to its end in one call: once one returns, DuckDB has finished the statement.
WHOLE = ("fetchall", "df", "fetchdf", "fetch_df", "fetchnumpy", "arrow", "fetch_arrow_table", "to_arrow_table", "pl",
         "torch", "tf")
# Methods that hand out a result piece by piece: refused, because an unfinished result stops the checkpoint.
STREAMING = ("fetch_df_chunk", "fetch_record_batch", "to_arrow_reader", "fetch_arrow_reader")
# How long a result may sit unread, its cursor idle, before the watch discards it, and the watch's period.
ABANDON_SECONDS = 30.0
WATCH_SECONDS = 10.0
# A write-ahead log this large means the automatic checkpoint (16 MiB) is not running: the watch says why.
WAL_ALERT_MB = 64


# Statements DuckDB runs to their end inside execute(): their result (a count or a flag) holds nothing open. Any other
# statement that returns rows (SELECT, WITH, FROM, VALUES, SHOW, DESCRIBE, PRAGMA, CALL, ...) streams.
FINISHED = frozenset(("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "BEGIN", "START", "COMMIT", "ROLLBACK",
                      "ABORT", "END", "SET", "RESET", "CHECKPOINT", "FORCE", "COPY", "ATTACH", "DETACH", "USE",
                      "INSTALL", "LOAD", "VACUUM", "ANALYZE", "EXPORT", "IMPORT", "TRUNCATE", "PREPARE",
                      "DEALLOCATE", "COMMENT"))


def _head(args):
    text = args[0] if args and isinstance(args[0], str) else ""
    return " ".join(text.split())[:160]


def _first_word(text):
    """The statement's first keyword, upper case, past leading comments and brackets ('' if none)."""
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace() or text[i] == "(":
            i += 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    j = i
    while j < n and (text[j].isalpha() or text[j] == "_"):
        j += 1
    return text[i:j].upper()


class _Slot:
    """One DuckDB cursor (or the connection itself) whose results are never left half read.

    Why (DuckDB 2.0.1, measured 16 Dec 2026 on a 19.8M-row copy of the minute bars table): a SELECT streams. Until its
    result is read to the end, the statement's transaction stays open, and while any transaction is open DuckDB
    skips its automatic checkpoint once a later write that updates or deletes existing rows has committed (the old
    row versions must be kept for that reader; pure inserts still checkpoint). The live writers update: the collector
    re-upserts the forming minute every 2 s, history updates changed rows and deletes filled gaps. `fetchone()` leaves the result open, even on a
    one-row aggregate (`SELECT max(...)`, `count(*)`, `... LIMIT 1`): DuckDB ends a stream only when a read finds its
    end. So do `fetchmany` and a SELECT whose rows are never fetched. On a cursor that then sits idle (a background thread's
    long-lived cursor, the connection itself) the write-ahead log grew without limit (111 MB after 60 history
    stores), each upsert got slower (0.3 s to 18-20 s) and a manual CHECKPOINT was refused ("there are other write
    transactions active"). With every result finished, the same stores held at 0.25 s and the log was checkpointed.

    So, for every statement run through the gate:
      * `fetchone` and `fetchmany` read the whole result once (`fetchall`) and serve the rows from memory, in order,
        with DuckDB's own row values: the transaction ends at the first fetch;
      * reads that take a result whole (WHOLE) pass straight through; piecewise readers (STREAMING) are refused;
      * a result nobody reads is discarded by the watch once it and its cursor have been idle ABANDON_SECONDS; a later
        read of it raises ResultAbandoned naming the statement, instead of the database silently degrading.
    `execute` returns this object, as DuckDB returns the cursor itself, so `cursor.execute(...).fetchone()` and
    `cursor.execute(...); cursor.fetchone()` both work. Operations on one slot are serialised by its lock (DuckDB
    refuses a second call on a busy cursor instead of waiting); `close` and `interrupt` never wait on it, so shutdown
    can stop a statement that is running."""

    def __init__(self, raw):
        self._raw = raw
        self._lock = RLock()
        self.user = current_thread().name
        self._rows = None          # the whole result, read by the first fetchone/fetchmany
        self._at = 0               # the next of those rows to hand out
        self._pending = None       # (statement head, monotonic start) of a result not yet read to its end
        self._abandoned = None     # the statement whose unread result the watch discarded
        self._description = None
        self._used = monotonic()   # last call through this slot
        self._txn = None           # (monotonic start, thread) of an explicit transaction left open by BEGIN

    # ---- statements ------------------------------------------------------------------------------------------
    def _run(self, method, args, kwargs):
        with self._lock:
            self.user = current_thread().name
            self._used = monotonic()
            self._rows = self._abandoned = self._pending = self._description = None
            getattr(self._raw, method)(*args, **kwargs)
            self._description = self._raw.description
            word = _first_word(args[0]) if args and isinstance(args[0], str) else ""
            if word in ("BEGIN", "START"):
                self._txn = (self._used, self.user)
            elif word in ("COMMIT", "ROLLBACK", "ABORT", "END"):
                self._txn = None
            if self._description is not None and word not in FINISHED:
                self._pending = (_head(args), self._used)
            return self

    def execute(self, *args, **kwargs):
        return self._run("execute", args, kwargs)

    def executemany(self, *args, **kwargs):
        return self._run("executemany", args, kwargs)

    # ---- reads -------------------------------------------------------------------------------------------------
    def _check(self):
        if self._abandoned is not None:
            raise ResultAbandoned(f"the rows of \"{self._abandoned}\" were left unread and discarded")

    def _buffer(self):
        if self._rows is None:
            self._check()
            self._rows, self._at = self._raw.fetchall(), 0
            self._pending = None
        return self._rows

    def _take(self, count):
        rows = self._buffer()
        out = rows[self._at:self._at + count] if count is not None else rows[self._at:]
        self._at += len(out)
        return out

    def fetchone(self):
        with self._lock:
            self._used = monotonic()
            out = self._take(1)
            return out[0] if out else None

    def fetchmany(self, size=1):
        with self._lock:
            self._used = monotonic()
            return self._take(max(0, int(size)))

    def fetchall(self):
        with self._lock:
            self._used = monotonic()
            if self._rows is not None:
                return self._take(None)
            self._check()
            out = self._raw.fetchall()
            self._pending = None
            return out

    def _whole(self, name, *args, **kwargs):
        with self._lock:
            self._used = monotonic()
            if self._rows is not None:  # rows already taken out by fetchone: give the rest as DuckDB would
                if name in ("df", "fetchdf", "fetch_df"):
                    import pandas
                    return pandas.DataFrame.from_records(self._take(None),
                                                         columns=[d[0] for d in self._description or ()])
                raise TypeError(f"{name}() after fetchone()/fetchmany() is not supported through the database gate")
            self._check()
            out = getattr(self._raw, name)(*args, **kwargs)
            self._pending = None
            return out

    @property
    def description(self):
        return self._description if self._description is not None else self._raw.description

    # ---- the watch (other thread) ------------------------------------------------------------------------------
    def _pending_age(self, now):
        pending = self._pending
        return None if pending is None else now - max(pending[1], self._used)

    def _discard(self, now, idle):
        """Finish an unread result whose cursor has been idle `idle` seconds; never waits for the owner. True if
        a result was discarded."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            age = self._pending_age(now)
            if age is None or age < idle:
                return False
            head = self._pending[0]
            try:
                self._raw.execute("SELECT 1").fetchall()  # replaces (and so finishes) the open result
            except duckdb.Error:
                return False
            self._pending, self._abandoned, self._rows = None, head or "a statement", None
            return True
        finally:
            self._lock.release()

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in WHOLE:
            return lambda *args, **kwargs: self._whole(name, *args, **kwargs)
        if name in STREAMING:
            raise AttributeError(f"{name}() streams a result piece by piece, which stops DuckDB's checkpoint; "
                                 "use fetchall() or df() through the database gate")
        return getattr(self._raw, name)


class TrackedCursor(_Slot):
    """A DuckDB cursor that records which thread last used it and leaves the gate's list when closed."""

    def __init__(self, raw, gate):
        super().__init__(raw)
        self._gate = gate
        self.closed = False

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


class DatabaseGate:
    """Wraps the process's DuckDB connection. cursor() hands out tracked cursors; statements on the connection itself
    go through one more slot (_Slot: results never left half read); close() and quiesce() stop it in order; the
    watch reports the write-ahead log and discards results left unread. Everything else goes straight to DuckDB."""

    def __init__(self, raw):
        self._raw = raw
        self._own = _Slot(raw)
        self._lock = Lock()
        self._cursors = []
        self._closing = None  # the thread allowed new cursors once quiesce began
        self.report = None  # what quiesce did, over every call: closed, interrupted, seconds, busy
        self._done = {"closed": 0, "interrupted": set(), "seconds": 0.0}
        self.state = {}  # the watch's last reading
        self._discarded = 0
        self._watch = None
        self._wal = None
        try:
            row = raw.execute("SELECT path FROM duckdb_databases() WHERE database_name = current_database()").fetchall()
            if row and row[0][0]:
                self._wal = str(row[0][0]) + ".wal"
        except Exception:  # an in-memory database or a stand-in: no log to watch
            pass

    # ---- statements on the connection itself ------------------------------------------------------------------
    def execute(self, *args, **kwargs):
        return self._own.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self._own.executemany(*args, **kwargs)

    def fetchone(self):
        return self._own.fetchone()

    def fetchmany(self, size=1):
        return self._own.fetchmany(size)

    def fetchall(self):
        return self._own.fetchall()

    @property
    def description(self):
        return self._own.description

    # ---- the watch -------------------------------------------------------------------------------------------
    def wal_mb(self):
        try:
            return round(os.path.getsize(self._wal) / 1048576, 1) if self._wal else None
        except OSError:
            return 0.0

    def watch(self, idle=ABANDON_SECONDS, record=None):
        """One look: discard results left unread `idle` seconds on an idle cursor, then report the log size, the
        unread results and the explicit transactions still open. `record(kind, name, seconds, **extra)` (perf's
        recorder) gets one line per discarded result, and one line naming the holders while the log is over
        WAL_ALERT_MB. Never waits for a cursor that is in use."""
        now = monotonic()
        with self._lock:
            slots = list(self._cursors)
        slots.append(self._own)
        discarded = []
        for slot in slots:
            pending, user = slot._pending, slot.user
            age = slot._pending_age(now)
            if pending is not None and age is not None and age >= idle and slot._discard(now, idle):
                discarded.append({"user": user, "idle_s": round(age, 1), "sql": pending[0]})
        self._discarded += len(discarded)
        unread, open_txn = [], []
        for slot in slots:
            pending, txn, age = slot._pending, slot._txn, slot._pending_age(now)
            if pending is not None and age is not None:
                unread.append({"user": slot.user, "s": round(age, 1), "sql": pending[0]})
            if txn is not None:
                open_txn.append({"user": txn[1], "s": round(now - txn[0], 1)})
        wal = self.wal_mb()
        self.state = {"wal_mb": wal, "cursors": len(slots) - 1, "unread": len(unread),
                      "unread_max_s": max((u["s"] for u in unread), default=0.0),
                      "txn_max_s": max((t["s"] for t in open_txn), default=0.0), "discarded": self._discarded}
        if record is not None:
            for item in discarded:
                record("database", "discarded", 0.0, **item)
            if wal is not None and wal >= WAL_ALERT_MB:
                record("database", "wal_high", 0.0, wal_mb=wal,
                       unread=sorted(unread, key=lambda u: -u["s"])[:5],
                       transactions=sorted(open_txn, key=lambda t: -t["s"])[:5])
        return self.state

    def start_watch(self, every=WATCH_SECONDS, idle=ABANDON_SECONDS, record=None):
        """Run watch() every `every` seconds on a daemon thread until quiesce or close."""
        if self._watch is not None:
            return
        stop = Event()

        def loop():
            while not stop.wait(every):
                try:
                    self.watch(idle, record)
                except Exception:  # the watch must never take the process down
                    pass
        self._watch = (stop, Thread(target=loop, name="database-watch", daemon=True))
        self._watch[1].start()

    def _stop_watch(self):
        if self._watch is not None:
            stop, thread = self._watch
            stop.set()
            if thread is not current_thread():
                thread.join(2)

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
        self._stop_watch()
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
        self._stop_watch()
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
        if name in WHOLE or name in STREAMING:
            return getattr(self._own, name)
        return getattr(self._raw, name)
