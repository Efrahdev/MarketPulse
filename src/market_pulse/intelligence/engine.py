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
Each published reading is written to the decision journal (journal.py, plan B1) with what the workspace serves.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from threading import Event, Lock, Thread
import json
import time as clock_time
import traceback

from market_pulse import journal
from market_pulse.admission import ADMISSION
from market_pulse.revisions import REVISIONS

from . import (api, availability, compute, institutional, intraday, quality, reference, research, schema,
               impulse, selection, snapshots, transitions, universe)
from .settings import model, version


def now_ist():
    return datetime.now(availability.IST)


def selection_versions(cfg=None):
    return {name: selection.block_version(name, cfg) for name in ("selection", "transitions", "impulse", "radar")}


class Engine:
    def __init__(self, db, published=api.PUBLISHED, clock=now_ist, row_reader=None, poll=20.0, bucket_reader=None,
                 atlas_store=None, atlas_spawn=None):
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
        self.atlas_stepped = False     # this step already ran its Atlas share (right after a daily publication)
        self.failures = 0
        self.runs = 0
        self.last_success = None
        self.last_error = None
        self.live = None               # today's live shortlist (transitions.LiveList)
        self.live_journal = []         # today's candidate events (newest last)
        from . import atlas, atlas_publisher
        self.monotonic = clock_time.monotonic
        # Forward Atlas map: own target and bounded retry (atlas.Retry), built off this step's lock on one
        # low-priority background thread (atlas_publisher.Publisher); the step only hands over the database part.
        extra = {"spawn": atlas_spawn} if atlas_spawn is not None else {}
        self.atlas = atlas_publisher.Publisher(atlas_store or atlas.STORE, clock=lambda: self.clock(),
                                               monotonic=lambda: self.monotonic(), admission=ADMISSION,
                                               wake=self.wake.set, **extra)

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
        self.atlas.shutdown()          # a running map build is cancelled; anything finishing later is refused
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
                    self.atlas_stepped = False
                    done["daily"] = self.daily(conn)    # a new daily publication starts the map build at once
                    ADMISSION.pause()
                    done["intraday"] = self.intraday(conn)
                    ADMISSION.pause()
                    if not self.atlas_stepped:          # unchanged daily data: retries and switch changes only
                        self.atlas_now(conn)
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
        from . import membership_history

        counters = REVISIONS.frozen()

        observation = membership_history.runtime_observation(
            self.clock
        )

        key = (
            counters.eod,
            counters.instruments,
            version(),
            observation.content_sha256
        )

        if key == self.setup_key:
            return

        schema.ensure(conn)
        membership_history.ensure(conn)
        membership_history.record(conn, observation)

        today = observation.observed_at.astimezone(
            availability.IST
        ).date()

        _, captured_classification = observation.decode()

        reference.sync_classification(
            conn, today, current=captured_classification
        )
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
        reference_digest = (
            self.setup_key[-1] if self.setup_key else None
        )

        key = (
            session, counters.eod, counters.delivery,
            version(),
            tuple(sorted(selection_versions().items())),
            reference_digest
        )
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
        latest_snap = latest_sel = None
        quality.store(conn, result.coverage, result.issues)
        universe.store(conn, result.inputs.panel, result.eligible, result.reason,
                       sessions=None if not stored else set(sessions[-5:]))
        for t, day in enumerate(sessions):
            fpi = lambda rs, row=t: institutional.daily_overlay(
                conn, result, row, rs
            )
            last = t == len(sessions) - 1
            fp = snapshots.fingerprint(result, t)
            if stored.get(day) == fp and not last:
                continue
            if stored.get(day) == fp and last:
                latest_snap = snapshots.build(result, t, clock="daily", fpi=fpi)
                latest_sel = selection.evaluate(result, t)
                snapshots.attach_selection(latest_snap, latest_sel)
                latest_snap.snapshot_id = conn.execute("""SELECT max(snapshot_id) FROM intel.snapshot
                    WHERE clock='daily' AND as_of_session=? AND input_fingerprint=?""", [day, fp]).fetchone()[0]
                continue
            replayed = now >= availability.daily_decision_time(day)
            snap = snapshots.build(result, t, clock="daily", replayed=replayed, fpi=fpi if last else None,
                                   full_stocks=last)
            sel = selection.evaluate(result, t)
            snapshots.attach_selection(snap, sel)
            if not last:  # an earlier session written in a catch-up: stock rows keep their scores only
                snap = snapshots.slim(snap)
            signal_rows = snapshots.signal_rows(result, sessions) if last else ()
            snapshots.publish(conn, snap, signal_rows, make_current=last)
            published += 1
            if last:
                latest_snap, latest_sel = snap, sel
            ADMISSION.pause()
        report = research.run(result)
        events = self.journal(conn)
        self.daily_result = result
        self.daily_bundle = api.Bundle(latest_snap, result, events, report, self.candidate_history(conn, sessions))
        self.daily_bundle.selected[latest_snap.row] = latest_sel   # the selection the snapshot recorded, not a rerun
        self.record_decision(conn, "daily", self.daily_bundle, latest_snap.row, now)
        # The previous Atlas map is refused before this bundle is visible, with no map commit in between.
        self.atlas.daily_gate(lambda: self.atlas_target(session, self.published.generation + 1),
                              lambda: self.published.put(self.daily_bundle))
        # Start the map build now, on this step's own connection (database tail only; the build runs on its own
        # low-priority thread), before the workspace warm-up, the volume-profile pre-read and the intraday refresh,
        # which on a cold start in market hours can take longer than a minute. Candidate 24.
        self.atlas_now(conn)
        self.warm(self.daily_bundle, range(max(1, len(sessions) - 5), len(sessions)))
        for day in sessions[-3:]:
            snapshots.prune_intraday(conn, day, model()["intraday"]["retain_every_slots"])
        self.warm_profile(conn, result.inputs.panel.symbols, availability.next_session(session))
        self.daily_key = key
        ms = round((clock_time.perf_counter() - started) * 1000)
        self.published.set_status(state="current", detail=f"Daily snapshot of {session} ({published} written, {ms} ms)",
                                  at=now.isoformat())
        self._log("daily", "published" if published else "unchanged", published, f"{session} {ms} ms", conn)
        return f"published {published}"

    def atlas_now(self, conn):
        """Run this step's Atlas share once (outcome in self.atlas.last; retried on its own, not with the daily
        key). An Atlas-only error never fails the Rotation step."""
        self.atlas_stepped = True
        try:
            self.atlas_step(conn)
        except Exception as exc:
            print(f"Atlas step failed ({type(exc).__name__}: {exc}); Rotation continues.", flush=True)

    def atlas_target(self, session, generation=None):
        """What the map must match: the daily publication (session, generation) and the warm-start files' stamp.
        `generation`: the one the daily put is about to make (the engine thread is the only writer)."""
        from . import atlas_warmstart
        bundle = self.daily_bundle
        return {"session": session.isoformat(),
                "daily_generation": self.published.generation if generation is None else generation,
                "warmstart": atlas_warmstart.signature(),
                # The daily Rotation snapshot row this map is for (persistent id; a same-day correction writes a new
                # row). The Relative Strength chart pairs the map with the workspace reply whose meta names the same
                # row, so both axes come from one daily evidence generation. Equality-compared only, like the rest.
                "daily_snapshot_id": bundle.snap.snapshot_id
                if bundle is not None and bundle.snap.session == session else None}

    def atlas_step(self, conn):
        """Start the Forward Atlas map build for the current daily data when it is due (atlas.Retry decides: once
        per target, bounded backoff on failure, nothing on an unchanged published target). Never in a request.
        Only the database part is read here; the build runs on its own background thread and never holds this
        step's lock. A changed warm-start manifest or archive folder (two file stats per step) makes a new target."""
        from . import atlas_warmstart
        if self.atlas.held is not None and self.daily_bundle is not None:   # the daily gate could not name it
            self.atlas.due(self.atlas_target(self.daily_bundle.snap.session))
        target = self.atlas.target
        if target is not None:
            stamp = atlas_warmstart.signature()
            if stamp != target.get("warmstart"):
                self.atlas.due({**target, "warmstart": stamp})
        return self.atlas.step(lambda t: self.prepare_atlas(conn, t), self.monotonic())

    def prepare_atlas(self, conn, target):
        """The engine-thread part of a map build, on this step's own reader: the dated database inputs (bounded: the
        tail after the warm-start boundary, or the whole database inputs when no warm-start is configured). Returns
        the Work for the background thread, which holds no connection: archive prefix, private in-memory join,
        canonical cells and encoded body, cut to the latest completed freeze (atlas_latest.prepare). Off with
        config/atlas.json "producer_enabled": false. Writes nothing. When the warm-start is configured but
        unavailable, nothing is published."""
        from . import atlas_inputs, atlas_latest, atlas_publisher, atlas_warmstart, membership_history
        store = self.atlas.store
        session = datetime.fromisoformat(target["session"]).date()
        bundle = self.daily_bundle
        started = clock_time.perf_counter()
        evidence = atlas_warmstart.snapshot(conn, session, assumed=membership_history.runtime_observation(self.clock))
        snapshot_ms = round((clock_time.perf_counter() - started) * 1000, 1)
        extra = {"snapshot_ms": snapshot_ms}

        def run(pause):
            t0 = clock_time.perf_counter()
            m, warm = atlas_warmstart.inputs_from(evidence, pause=pause)
            extra["read_ms"] = round((clock_time.perf_counter() - t0) * 1000, 1)
            extra["warmstart"] = warm
            current = store.current
            prepared = atlas_latest.prepare(m, effective=atlas_inputs.effective_time, pause=pause,
                                            current_key=current[0] if current is not None else None,
                                            session=session)
            print(f"Atlas map for {session} ready to publish: {prepared.meta} {extra}", flush=True)
            return prepared

        def still_valid():
            return self.daily_bundle is bundle and atlas_warmstart.signature() == target.get("warmstart")

        return atlas_publisher.Work(run, still_valid, extra)

    def warm(self, bundle, rows):
        """Build the Rotation workspace replies of recent rows now (newest first), so the page opens from the
        cache. Each row is about 30 ms of numpy; the engine pauses for user requests between rows."""
        for t in sorted(rows, reverse=True):
            ADMISSION.pause()
            try:
                bundle.board("workspace", t)
            except Exception as exc:  # a request builds it again (and reports the error)
                print(f"Rotation workspace warm-up of row {t} failed ({type(exc).__name__}: {exc}).", flush=True)
                return

    def candidate_history(self, conn, sessions):
        """Recorded live shortlists and journals of the sessions in memory (for past dates on the page)."""
        lo = sessions[0]
        events, lists = {}, {}
        for day, at, sym, ev, bucket, status, reason in conn.execute("""
                SELECT session, observed_at, symbol, event, bucket, status, reason FROM intel.candidate_event
                WHERE session >= ? ORDER BY session, observed_at, symbol""", [lo]).fetchall():
            events.setdefault(day.isoformat(), []).append(
                {"at": transitions.ist(at), "symbol": sym, "event": ev,
                 "bucket": bucket, "status": status, "reason": reason})
        for day in sorted({d for (d,) in conn.execute(
                "SELECT DISTINCT session FROM intel.live_shortlist WHERE session >= ?", [lo]).fetchall()}):
            live = transitions.load(conn, day)
            if live is not None:
                lists[day.isoformat()] = live.view()
        daily, recorded = {}, {}
        for sid, clock, day, as_of, replayed, created, summary in conn.execute("""
                SELECT snapshot_id, clock, as_of_session, as_of_time, replayed, created_at,
                       json_extract(summary_json, '$.selection') AS sel FROM intel.snapshot
                WHERE as_of_session >= ? AND model_version = ? ORDER BY snapshot_id""", [lo, version()]).fetchall():
            sel = json.loads(summary) if summary else None
            if clock == "daily":  # the newest one of a session wins; an earlier one means this is a correction
                prev = daily.get(day.isoformat())
                daily[day.isoformat()] = {"snapshot_id": sid, "replayed": bool(replayed),
                                          "corrected": prev is not None, "created_at": transitions.ist(created)}
            else:
                recorded.setdefault(day.isoformat(), []).append(
                    {"snapshot_id": sid, "as_of": transitions.ist(as_of),
                     "shortlist": (sel or {}).get("shortlist"), "counts": (sel or {}).get("counts")})
        return {"events": events, "lists": lists, "snapshots": daily, "recorded": recorded}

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
        t = result.inputs.panel.T - 1
        cfg = selection.config()
        strict = selection.evaluate(result, t, cfg)
        ADMISSION.pause()
        loose = selection.evaluate(result, t, transitions.relaxed(cfg))
        snap = snapshots.build(result, t, clock="intraday")
        snapshots.attach_selection(snap, strict)
        slim = snapshots.slim(snap)
        snapshots.publish(conn, slim, ())
        snap.snapshot_id = slim.snapshot_id
        ADMISSION.pause()
        self.step_live(conn, today, result, strict, loose, snap.snapshot_id, cfg)
        ADMISSION.pause()
        try:  # a research diagnostic: its failure never blocks the intraday snapshot
            imp = impulse.compute(result, intraday.PROFILE.history, cfg)
        except Exception as exc:
            imp = {"status": "error", "detail": f"{type(exc).__name__}: {exc}"}
        bundle = api.Bundle(snap, result, self.daily_bundle.journal if self.daily_bundle else [],
                            self.daily_bundle.research if self.daily_bundle else None,
                            {**(self.daily_bundle.extras if self.daily_bundle else {}), "live": self.live.view(), "impulse": imp,
                             "events": {**((self.daily_bundle.extras if self.daily_bundle else {}).get("events") or {}),
                                        today.isoformat(): list(self.live_journal)}})
        bundle.selected[t] = strict
        if self.daily_bundle is not None:  # the pre-market reading is the daily generation's last row
            bundle.selected[t - 1] = self.daily_bundle.selection_at(self.daily_bundle.snap.row)
        self.record_decision(conn, "intraday", bundle, t, now)
        self.published.put(bundle)
        self.warm(bundle, [t])
        self.intraday_key = key
        ms = round((clock_time.perf_counter() - started) * 1000)
        self.published.set_status(state="current", detail=f"Intraday snapshot {today} slot {slot} ({ms} ms)",
                                  at=now.isoformat())
        self._log("intraday", "published", 1, f"slot {slot} {ms} ms", conn)
        return "published"

    def step_live(self, conn, today, result, strict, loose, snapshot_id, cfg):
        """Advance today's live shortlist with this reading (transitions.py) and store it with its journal.
        The pre-market list is the daily generation's shortlist of the previous session, frozen for the day."""
        at = result.inputs.panel.as_of_time.isoformat()
        if self.live is None or self.live.session != today:
            self.live = transitions.load(conn, today)
            self.live_journal = transitions.journal(conn, today) if self.live is not None else []
        if self.live is None:
            pre = self.daily_bundle.selection_at(self.daily_bundle.snap.row)
            rows = sorted((r for r in pre["rows"] if r.get("shortlisted")), key=lambda r: r["shortlisted"])
            self.live = transitions.LiveList.start(today, rows, at)
        if self.live.last_at is not None and at <= self.live.last_at:
            return  # a reading already applied (a restart, or Kite history revised an earlier slot)
        transitions.step(self.live, strict, loose, at, cfg)
        new = [{k: v for k, v in e.items() if k != "session"} for e in self.live.events]
        transitions.save(conn, self.live, snapshot_id, selection_versions(cfg))
        self.live_journal.extend(new)

    def record_decision(self, conn, clock, bundle, t, now):
        """Plan B1: write this reading's candidates to the decision journal, with the counts the workspace serves
        (selection at row t and the live list beside it). A failure is logged in intel.engine_run and never
        blocks the reading."""
        try:
            from market_pulse import perf
            sel, live, snap = bundle.selection_at(t), bundle._extras_at(t)["live"], bundle.snap
            cfg = selection.config()
            versions = {"model": version(), **{b: selection.block_version(b, cfg) for b in ("selection", "transitions")}}
            journal.record(
                conn, product="rotation", session=bundle.result.inputs.panel.sessions[t], decided_at=now,
                candidates=journal.rotation_candidates(sel, live), screen_counts=journal.rotation_screen_counts(sel, live),
                screen=journal.rotation_screen(sel, live), data_cutoff=snap.as_of_time,
                feed_revision=f"snapshot {snap.snapshot_id} inputs {snap.fingerprint}",
                calc_version=", ".join(f"{k} {v}" for k, v in versions.items()),
                settings_hash=journal.sha256({"model": model(), "selection": cfg})[:16],
                build=perf.IDENTITY.get("build"), commit=perf.IDENTITY.get("commit"),
                detail={"clock": clock, "snapshot_id": snap.snapshot_id, "decision_time": snap.decision_time,
                        "provisional": bool(snap.provisional), "replayed": bool(snap.replayed),
                        "funnel": {f["stage"]: f["count"] for f in sel["funnel"]},
                        "observed": sel["counts"].get("early_observation", 0)},
                decision_key=["rotation", clock, snap.snapshot_id, snap.fingerprint])
        except Exception as exc:  # noqa: BLE001  the journal never blocks a reading; the failure is on record
            self._log("journal", "failed", 0, f"{clock} {type(exc).__name__}: {exc}"[:500], conn)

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
