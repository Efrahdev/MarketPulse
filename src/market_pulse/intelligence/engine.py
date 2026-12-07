"""The rotation engine thread (21): publishes daily and intraday snapshots when their inputs change.

Runs inside the server process at `snapshot` priority (admission.py): it yields to the live collector and
to every user request at each pause point, and its work is short (a full daily calculation of 64 sessions
takes about 0.25 s of numpy; an intraday refresh scores one row). Requests never wait for it: the API serves
the last published generation from memory (api.py).

Daily clock: when NSE end-of-day data changes (REVISIONS.eod / delivery) or the model changes, the newest
session with NSE data is calculated. Sessions without a stored daily snapshot get one (flagged `replayed`
when built after their decision time); a session whose inputs changed gets a correction. The research
report is refreshed with it.
Intraday clock: during a regular session, once per completed 15-minute slot (and when Kite history changes
today's minutes), only when yesterday's NSE files are in (otherwise the 1-day return would be wrong).
Failures publish nothing; the previous generation stays and the status says why (21.2).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from threading import Event, Lock, Thread
import json
import time as clock_time
import traceback

from market_pulse.admission import ADMISSION
from market_pulse.revisions import REVISIONS

from . import (api, availability, compute, institutional, intraday, quality, reference, research, schema,
               snapshots, universe)
from .settings import model, version


def now_ist():
    return datetime.now(availability.IST)


class Engine:
    def __init__(self, db, published=api.PUBLISHED, clock=now_ist, row_reader=None, poll=20.0, bucket_reader=None):
        self.db = db
        self.published = published
        self.clock = clock
        self.bucket_reader = bucket_reader   # 15-minute buckets (None: market_view.read_buckets)
        self.row_reader = row_reader or (lambda c, p, s, a: intraday.provisional_row(c, p, s, a, read=bucket_reader))
        self.poll = poll
        self.stop_event = Event()
        self.wake = Event()            # run_now(): step without waiting for the next poll
        self.step_lock = Lock()        # one step at a time, whoever calls it
        self.thread = None
        self.daily_key = None
        self.daily_result = None
        self.daily_bundle = None
        self.intraday_key = None
        self.setup_key = None
        self.failures = 0
        self.runs = 0
        self.last_success = None
        self.last_error = None

    # ---- supervision (Control Centre) ---------------------------------------------------------------
    def status(self):
        """Health for a supervisor: plain values only, read without the database."""
        published = dict(self.published.status)
        daily = self.daily_bundle.snap if self.daily_bundle else None
        return {"running": self.thread is not None and self.thread.is_alive() and not self.stop_event.is_set(),
                "stage": published.get("state"), "detail": published.get("detail"),
                "last_success_ist": self.last_success.isoformat() if self.last_success else None,
                "last_error": self.last_error, "failures": self.failures, "runs": self.runs,
                "as_of": daily.as_of_time.isoformat() if daily else None,
                "updated_ist": published.get("at"), "generation": self.published.generation}

    def run_now(self):
        """Ask the engine thread for a step now (returns at once; safe from any thread). Steps never overlap:
        `step` holds a lock, and the thread is woken instead of running the step on the caller's thread."""
        self.wake.set()
        return {"queued": True, "running": self.thread is not None and self.thread.is_alive()}

    # ---- thread ----------------------------------------------------------------------------------
    def start(self):
        if self.thread is None:
            self.thread = Thread(target=self._run, name="rotation-engine", daemon=True)
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()

    def _run(self):
        if self.stop_event.wait(8):  # let sign-in and start-up writes go first
            return
        while not self.stop_event.is_set():
            self.step()
            self.wake.wait(self.poll)
            self.wake.clear()

    def step(self):
        """One check of both clocks. Returns what happened (tests and /api/rotation/status)."""
        with self.step_lock:
            return self._step()

    def _step(self):
        done = {}
        try:
            with ADMISSION.background("snapshot"):
                with self.db.cursor() as conn:
                    self.setup(conn)
                    ADMISSION.pause()
                    done["daily"] = self.daily(conn)
                    ADMISSION.pause()
                    done["intraday"] = self.intraday(conn)
            self.last_success = self.clock()
        except Exception as exc:
            self.failures += 1
            detail = f"{type(exc).__name__}: {exc}"
            self.last_error = {"at": self.clock().isoformat(), "detail": detail}
            print(f"Rotation engine step failed ({detail}).", flush=True)
            self.published.set_status(state="stale", detail=detail, at=self.clock().isoformat(),
                                      trace=traceback.format_exc(limit=3))
            self._log(None, "failed", 0, detail)
            done["error"] = detail
        self.runs += 1
        return done

    # ---- reference data (when NSE data or the model changes) ----------------------------------------
    def setup(self, conn):
        counters = REVISIONS.frozen()
        key = (counters.eod, counters.instruments, version())
        if key == self.setup_key:
            return
        schema.ensure(conn)
        today = self.clock().date()
        reference.sync_classification(conn, today)
        reference.sync_identity(conn)
        reference.sync_contracts(conn)
        reference.sync_adjustments(conn)
        availability.sync(conn)
        loaded, errors = institutional.load_inbox(conn)
        if errors:
            print("FPI inbox: " + "; ".join(errors), flush=True)
        settings = model()
        conn.execute("INSERT OR IGNORE INTO intel.model_registry VALUES (?,?,?)",
                     [version(settings), datetime.now(timezone.utc), json.dumps(settings, sort_keys=True)])
        self.setup_key = key

    # ---- daily clock -----------------------------------------------------------------------------
    def latest_session(self, conn):
        row = conn.execute("""SELECT max(s.trade_date) FROM clean.stock_eod_1d s
                              JOIN ref.trading_day d USING (trade_date) WHERE d.use_in_analysis""").fetchone()
        return row[0] if row else None

    def daily(self, conn):
        counters = REVISIONS.frozen()
        session = self.latest_session(conn)
        if session is None:
            self.published.set_status(state="waiting", detail="No NSE end-of-day data loaded yet.")
            return "no data"
        key = (session, counters.eod, counters.delivery, version())
        if key == self.daily_key and self.daily_bundle is not None:
            return "unchanged"
        started = clock_time.perf_counter()
        result = compute.run(compute.load_inputs(conn, session, "daily"))
        ADMISSION.pause()
        sessions = result.inputs.panel.sessions
        stored = {d: fp for d, fp in conn.execute("""
            SELECT as_of_session, arg_max(input_fingerprint, snapshot_id) FROM intel.snapshot
            WHERE clock='daily' AND model_version=? GROUP BY as_of_session""", [result.model_version]).fetchall()}
        now = self.clock()
        published = 0
        latest_snap = None
        quality.store(conn, result.coverage, result.issues)
        universe.store(conn, result.inputs.panel, result.eligible, result.reason,
                       sessions=None if not stored else set(sessions[-5:]))
        fpi = lambda rs: institutional.overlay(conn, availability.daily_decision_time(sessions[-1]),
                                               sorted({c.sector for c in result.inputs.classification.values()}), rs)
        for t, day in enumerate(sessions):
            last = t == len(sessions) - 1
            fp = snapshots.fingerprint(result, t)
            if stored.get(day) == fp and not last:
                continue
            if stored.get(day) == fp and last:
                latest_snap = snapshots.build(result, t, clock="daily", fpi=fpi)
                latest_snap.snapshot_id = conn.execute("""SELECT max(snapshot_id) FROM intel.snapshot
                    WHERE clock='daily' AND as_of_session=? AND input_fingerprint=?""", [day, fp]).fetchone()[0]
                continue
            replayed = now >= availability.daily_decision_time(day)
            snap = snapshots.build(result, t, clock="daily", replayed=replayed, fpi=fpi if last else None,
                                   full_stocks=last)
            if not last:  # an earlier session written in a catch-up: stock rows keep their scores only
                snap = snapshots.slim(snap)
            signal_rows = snapshots.signal_rows(result, sessions) if last else ()
            snapshots.publish(conn, snap, signal_rows, make_current=last)
            published += 1
            if last:
                latest_snap = snap
            ADMISSION.pause()
        report = research.run(result)
        journal = self.journal(conn)
        self.daily_result = result
        self.daily_bundle = api.Bundle(latest_snap, result, journal, report)
        self.published.put(self.daily_bundle)
        for day in sessions[-3:]:
            snapshots.prune_intraday(conn, day, model()["intraday"]["retain_every_slots"])
        self.warm_profile(conn, result.inputs.panel.symbols, availability.next_session(session))
        self.daily_key = key
        ms = round((clock_time.perf_counter() - started) * 1000)
        self.published.set_status(state="current", detail=f"Daily snapshot of {session} ({published} written, {ms} ms)",
                                  at=now.isoformat())
        self._log("daily", "published" if published else "unchanged", published, f"{session} {ms} ms", conn)
        return f"published {published}"

    def warm_profile(self, conn, symbols, day):
        """Read the next session's volume profile now (after the close or at start-up), so the first
        intraday refresh at 09:30 does not read 20 sessions of buckets while charts are in use."""
        if self.bucket_reader is None and not reference.has_table(conn, "market", "bars_1m"):
            return
        try:
            intraday.PROFILE.get(conn, symbols, day, self.bucket_reader)
        except Exception as exc:  # the intraday refresh reads it again when it needs it
            print(f"Rotation volume profile for {day} not read ({type(exc).__name__}: {exc}).", flush=True)

    def journal(self, conn):
        rows = conn.execute("""SELECT signal_id, entity_type, entity_id, status, opened_session, confirmed_session,
                                      closed_session, reason, payload FROM intel.signal
                               ORDER BY opened_session DESC, signal_id DESC LIMIT 300""").fetchall()
        out = []
        for sid, level, gid, status, opened, confirmed, closed, reason, payload in rows:
            body = json.loads(payload) if payload else {}
            out.append({"signal_id": sid, "level": level, "group_id": gid, "status": status,
                        "opened": opened.isoformat(), "confirmed": confirmed.isoformat() if confirmed else None,
                        "closed": closed.isoformat() if closed else None, "reason": reason,
                        "evidence": body.get("evidence"), "events": body.get("events")})
        return out

    # ---- intraday clock --------------------------------------------------------------------------
    def intraday(self, conn):
        now = self.clock()
        today = now.date()
        cfg = model()["intraday"]
        start = time.fromisoformat(cfg["start"])
        end = time.fromisoformat(cfg["end"])
        if not availability.regular_day(today) or not (start <= now.time() <= end):
            return "closed"
        if self.daily_result is None:
            return "no daily result"
        last_daily = self.daily_result.inputs.panel.sessions[-1]
        if last_daily >= today:
            return "session already final"
        if last_daily != availability.previous_session(today):
            self.published.set_status(state="waiting", detail=f"Intraday waits for NSE files of "
                                      f"{availability.previous_session(today)} (newest: {last_daily})")
            return "waiting for previous session"
        slot = intraday.last_complete_slot(today, now)
        if slot < 0:
            return "first slot not complete"
        counters = REVISIONS.frozen()
        key = (today, slot, counters.history_through(today), self.daily_key)
        if key == self.intraday_key:
            return "unchanged"
        started = clock_time.perf_counter()
        try:
            inputs = compute.load_inputs(conn, today, "intraday", now, self.row_reader,
                                         base=self.daily_result.inputs.panel)
        except LookupError:
            return "first slot not complete"
        ADMISSION.pause()
        result = compute.run(inputs, reuse=self.daily_result)
        ADMISSION.pause()
        snap = snapshots.build(result, result.inputs.panel.T - 1, clock="intraday")
        slim = snapshots.slim(snap)
        snapshots.publish(conn, slim, ())
        snap.snapshot_id = slim.snapshot_id
        self.published.put(api.Bundle(snap, result, self.daily_bundle.journal if self.daily_bundle else [],
                                      self.daily_bundle.research if self.daily_bundle else None))
        self.intraday_key = key
        ms = round((clock_time.perf_counter() - started) * 1000)
        self.published.set_status(state="current", detail=f"Intraday snapshot {today} slot {slot} ({ms} ms)",
                                  at=now.isoformat())
        self._log("intraday", "published", 1, f"slot {slot} {ms} ms", conn)
        return "published"

    def _log(self, clock, status, count, detail, conn=None):
        try:
            if conn is None:
                with self.db.cursor() as c:
                    self._write_log(c, clock, status, count, detail)
            else:
                self._write_log(conn, clock, status, count, detail)
        except Exception:
            pass

    def _write_log(self, conn, clock, status, count, detail):
        now = datetime.now(timezone.utc)
        conn.execute("INSERT INTO intel.engine_run VALUES (?,?,?,?,?,?)", [now, now, clock, status, count, detail])
