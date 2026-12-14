"""Forward Atlas publication off the Rotation step lock: one low-priority, cancellable background build.

Why: the map's archive read and compute take about 100 s on a cold start. Run inside the engine step they held the
step lock and the step's "snapshot" admission slot, so the next live tick waited for them.

How:
  - The engine step decides (atlas.Retry, unchanged policy) and, when a build is due, reads only the live-database
    part on its own reader (atlas_warmstart.snapshot: the database tail). That evidence is handed over whole and the
    engine keeps no reference to it, so no connection or cursor ever crosses threads.
  - One background thread then does the rest without the live database: the archive prefix, the private in-memory
    join, the canonical cells and the encoded body (atlas.prepare). It runs as admission kind "atlas", below every
    other kind, so at each pause point it waits while a tick, a request, a pre-build, history or chart warming runs.
  - Single flight: at most one build at a time. A newer target cancels the running build (at its next pause point)
    and becomes the only pending one; it starts on the next engine step once the old build has stopped.
  - Publication is one locked check-and-swap: the result goes live only if it still belongs to the current target,
    the same enabled period, the same daily bundle and the same warm-start files, and the publisher is not shut down.
    The publication time is taken at that swap and written into the body and the status together.
  - Failures keep the existing bounded backoff (atlas.Retry.record). A cancelled or outdated result is discarded,
    never counted as a failure, and never published.

Nothing here opens a database, writes anything, polls or starts a process: one daemon thread per build, which ends
with the build. The engine's existing wake event is set when a discarded build leaves a newer target waiting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, Lock, Thread
import time


CHANGED = "daily data or warm-start files changed"

# Readiness phases written into the store's status under "progress" (GET /api/rotation/atlas/status, and the 503
# body of the map route) while the map for the current target is not ready. Plain words in "detail" while pending.
PHASES = {
    "queued": "Waiting for the engine to read the database inputs for the map of {session}.",
    "reading": "Reading the database inputs for the map of {session}.",
    "building": "Building the map for {session} in the background (lowest priority, so it takes longer while "
                "the dashboard is busy).",
}


def date_mismatch(prepared, current, target):
    """Why a finished build may not be published for `target` on date grounds, or None.

    A new map must say it ends on the target session. A skip (same code and inputs) re-labels the map already
    published, so that map must end on the target session too: a skip can never bless a map for another date."""
    want = str(target.get("session")) if target else None
    if prepared.skip:
        meta = current[2] if current is not None else {}
        have, what = meta.get("last_session"), "the published map"
    else:
        have, what = prepared.meta.get("last_session"), "the built map"
    if not want or have != want:
        return f"Not published: {what} is for {have}, not the target session {want}."
    return None


class Cancelled(Exception):
    """The build was cancelled at a pause point (newer target, switch off, or shutdown)."""


@dataclass
class Work:
    """What the engine hands over for one build. `run(pause)` returns an atlas.Prepared. `still_valid()` is asked at
    the swap (live daily bundle and warm-start files unchanged). `extra` goes into the published meta."""
    run: object
    still_valid: object = lambda: True
    extra: dict = field(default_factory=dict)


@dataclass
class Job:
    number: int
    target: dict
    epoch: int
    started_at: object
    cancel: Event = field(default_factory=Event)
    thread: Thread | None = None

    def pause(self, yield_=None):
        if self.cancel.is_set():
            raise Cancelled()
        if yield_ is not None:
            yield_()
        if self.cancel.is_set():
            raise Cancelled()


def _thread_spawn(job, body):
    t = Thread(target=body, name=f"atlas-publish-{job.number}", daemon=True)
    job.thread = t
    t.start()


class Publisher:
    """The engine's Atlas publication: same interface as atlas.Retry for the engine (`due`, `step`, `target`,
    `last`, `store`), plus `shutdown`. `step(prepare, now)`: `prepare(target)` runs on the engine thread and returns
    a Work; the Work runs on a background thread."""

    def __init__(self, store, *, clock, monotonic=time.monotonic, spawn=_thread_spawn, admission=None, wake=None,
                 delays=None):
        from . import atlas
        self.retry = atlas.Retry(store) if delays is None else atlas.Retry(store, delays)
        self.store = store
        self.clock = clock
        self.monotonic = monotonic
        self.spawn = spawn
        self.admission = admission
        self.wake = wake or (lambda: None)
        self.lock = Lock()             # every store write and every publisher state change happens under it
        self.active = None
        self.preparing = False         # a step is reading the database part: counts as a build for single flight
        self.epoch = 0                 # bumped when the switch goes off or back on, and at shutdown
        self.jobs = 0
        self.discarded = 0
        self.closed = False
        self.held = None               # set when the daily gate could not name the new target: nothing old lands
        self.last_reason = None

    # ---- what the engine and the status read -------------------------------------------------------------
    @property
    def target(self):
        return self.retry.target

    @property
    def last(self):
        return self.retry.last

    def state(self):
        a = self.active
        return {"last": self.retry.last, "running": a is not None,
                "running_target": a.target if a is not None else None, "jobs": self.jobs,
                "discarded": self.discarded, "last_discard": self.last_reason, "closed": self.closed}

    # ---- engine thread ------------------------------------------------------------------------------------
    def due(self, target):
        """The daily publication changed: the map must now match `target`. A running build for another target is
        cancelled; the latest target is the only pending one."""
        with self.lock:
            self._due_locked(target)

    def _due_locked(self, target):
        self.held = None
        new = target != self.retry.target
        self.retry.due(target)
        a = self.active
        if a is not None and a.target != self.retry.target:
            a.cancel.set()
        if new:
            self._progress("queued", target)

    def _progress(self, phase, target, **fields):
        """Say where the map for `target` stands, in the store's status (under self.lock). Only while that target
        is the store's and its map is not ready; never touches a served map. Logged once per phase."""
        store = self.store
        try:
            st = store.status
            if store.target != target or st.get("state") in ("ready", "disabled"):
                return
            now = self.clock()
            prev = st.get("progress") or {}
            queued = prev.get("queued_at") if prev.get("target_session") == target.get("session") else None
            progress = {"phase": phase, "at": now.isoformat(), "target_session": target.get("session"),
                        "queued_at": queued or now.isoformat(), **fields}
            note = {"progress": progress}
            if st.get("state") == "pending" and phase in PHASES:
                note["detail"] = PHASES[phase].format(session=target.get("session"))
            store.note(**note)
            extra = "".join(f", {k} {v}" for k, v in fields.items())
            print(f"Atlas map for {target.get('session')}: {phase} at {now.isoformat(timespec='seconds')}"
                  f" (queued {progress['queued_at'][11:19]}{extra}).", flush=True)
        except Exception:                             # progress is a report: it never stops a build
            pass

    def daily_gate(self, make_target, expose):
        """Expose new daily data with the old map already refused, and no map commit in between.

        Under this publisher's lock (the one every commit takes): first the map's new target is set, so the store
        stops serving the previous map (pending, last good kept as a dated record) and any running build for the
        old target is cancelled and can no longer land; then `expose()` publishes the new daily bundle. A reader
        therefore never sees the new daily data beside the old map as current. An Atlas-only error here holds the
        map (refused, nothing old lands) and never stops the daily publication; an error from `expose()` is the
        daily publication's own and propagates as before. Returns the target set, or None when held."""
        with self.lock:
            target = None
            try:
                target = make_target()
                self._due_locked(target)
            except Exception as exc:
                target = None
                self._hold_locked(f"{type(exc).__name__}: {exc}")
            expose()
            return target

    def _hold_locked(self, detail):
        self.held = detail
        self.epoch += 1
        a = self.active
        if a is not None:
            a.cancel.set()
        try:
            self.store.fail(f"Map held: the new daily target could not be set ({detail}).")
        except Exception:
            pass
        self.retry.last = "held"
        print(f"Atlas map held: {detail}.", flush=True)

    def step(self, prepare, now: float) -> str:
        """One engine step's share: decide, and start at most one build. Never waits for a build."""
        with self.lock:
            if self.closed:
                self.retry.last = "closed"
                return self.retry.last
            if self.held is not None:                 # waits for the next daily target; nothing old is rebuilt
                self.retry.last = "held"
                return self.retry.last
            store, a = self.store, self.active
            if not store.enabled():
                if a is not None:
                    a.cancel.set()
                if not self.retry.off:
                    self.epoch += 1
                return self.retry.decide(now)        # "disabled": the store says so; a late result is refused
            if self.retry.off:                        # switched back on: a fresh period, older builds never land
                self.epoch += 1
                self.retry.reenable()
            if self.preparing:
                self.retry.last = "running"
                return self.retry.last
            if a is not None:
                if a.target != self.retry.target or a.epoch != self.epoch:
                    a.cancel.set()
                    self.retry.last = "cancelling"
                else:
                    self.retry.last = "running"
                return self.retry.last
            if self.retry.decide(now) != "run":
                return self.retry.last
            target, epoch = self.retry.target, self.epoch
            self.preparing = True
            self._progress("reading", target)
        try:
            work = prepare(target)                    # live-database part, on the engine's own reader
        except Exception as exc:                      # the database part failed: same backoff as before
            with self.lock:
                self.preparing = False
                if self.closed or target != self.retry.target or epoch != self.epoch:
                    self.retry.last = "discarded"
                    return self.retry.last
                detail = f"{type(exc).__name__}: {exc}"
                self.store.fail(detail)
                self._progress("failed", target)
                print(f"Atlas map for {target.get('session')}: database part failed ({detail}).", flush=True)
                return self.retry.record(None, now, target)
        with self.lock:
            self.preparing = False
            if self.closed or target != self.retry.target or epoch != self.epoch or not self.store.enabled():
                self.retry.last = "discarded"
                return self.retry.last
            self.jobs += 1
            job = Job(self.jobs, target, epoch, self.clock())
            self.active = job
            try:
                self.spawn(job, lambda: self._run(job, work))
            except Exception as exc:                  # no thread: Atlas fails alone, on its bounded backoff
                self.active = None
                detail = f"Could not start the map build ({type(exc).__name__}: {exc})"
                self.store.fail(detail)
                self._progress("failed", target)
                print(f"Atlas map for {target.get('session')}: {detail}.", flush=True)
                return self.retry.record(None, now, target)
            self.retry.last = "started"
            self._progress("building", target, job=job.number, snapshot_ms=work.extra.get("snapshot_ms"))
            return self.retry.last

    def shutdown(self, timeout: float = 0.0):
        """Stop: cancel the running build and refuse anything that finishes later."""
        with self.lock:
            self.closed = True
            self.epoch += 1
            a = self.active
            if a is not None:
                a.cancel.set()
        if a is not None and a.thread is not None and timeout > 0:
            a.thread.join(timeout)

    # ---- background thread --------------------------------------------------------------------------------
    def _run(self, job: Job, work: Work):
        adm = self.admission
        yield_ = adm.pause if adm is not None else None
        pause = lambda: job.pause(yield_)
        outcome = None
        try:
            pause()
            if adm is not None:
                with adm.background("atlas"):
                    prepared = work.run(pause)
            else:
                prepared = work.run(pause)
            outcome = ("ok", prepared)
        except Cancelled:
            outcome = ("cancelled", None)
        except Exception as exc:
            outcome = ("error", f"{type(exc).__name__}: {exc}")
        self._finish(job, work, outcome)

    def _stale(self, job: Job, work: Work):
        if self.closed:
            return "shut down"
        if self.held is not None:
            return "held"
        if job.cancel.is_set():
            return "cancelled"
        if job.epoch != self.epoch:
            return "switch changed"
        if job.target != self.retry.target or self.store.target != job.target:
            return "newer target"
        if not self.store.enabled():
            return "switched off"
        try:
            if not work.still_valid():
                return CHANGED
        except Exception as exc:
            return f"validity check failed ({type(exc).__name__})"
        return None

    def _finish(self, job: Job, work: Work, outcome):
        kind, value = outcome
        wake = False
        with self.lock:
            if self.active is job:
                self.active = None
            reason = "cancelled" if kind == "cancelled" else self._stale(job, work)
            if reason is None and kind == "ok" and value.skip:
                cur = self.store.current
                if cur is None or cur[0] != value.key:
                    reason = "published map changed"
            if reason is None and kind == "ok":
                mismatch = date_mismatch(value, self.store.current, job.target)
                if mismatch is not None:                  # refused like a failed build: no map, bounded backoff
                    kind, value = "error", mismatch
            if reason == CHANGED:
                # Same target, but its inputs moved under the build (the daily bundle or the warm-start files
                # changed without a new target yet). Never published; counted on the bounded backoff, so a
                # change that keeps happening cannot restart the build forever.
                self.discarded += 1
                self.last_reason = reason
                self.store.fail(f"Not published: the {reason} during the build.")
                self._progress("failed", job.target, job=job.number)
                self.retry.record(None, self.monotonic(), job.target)
            elif reason is not None:
                self.discarded += 1
                self.last_reason = reason
                self.retry.last = "discarded"
                wake = not self.closed and self.retry.target is not None
            elif kind == "error":
                self.store.fail(value)
                self._progress("failed", job.target, job=job.number)
                self.retry.record(None, self.monotonic(), job.target)
            else:
                from . import atlas
                extra = {**work.extra, "build_started_at": job.started_at.isoformat()}
                meta = atlas.commit(value, at=self.clock(), store=self.store, target=job.target, extra=extra)
                self.retry.record(meta, self.monotonic(), job.target)
        label = self.last_reason if self.retry.last == "discarded" or reason == CHANGED else (value if kind == "error" else "")
        print(f"Atlas build {job.number} for {job.target.get('session')}: {self.retry.last} {label}".rstrip() + ".",
              flush=True)
        if wake:
            self.wake()                               # the engine's existing wake: start the pending target now
