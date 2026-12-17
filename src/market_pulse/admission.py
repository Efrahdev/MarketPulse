"""One priority order for all work in the process (latency plan Phase 4).

Everything runs in one Python process, so background work slows the user's clicks even when it uses a
different database cursor: Python runs one thread at a time. Background work therefore stops at safe
points and lets more urgent work go first. Highest first:

    ingest      the live collector's database writes (never waits)
    foreground  a user's request being computed (chart, dashboard, any page)
    snapshot    a dashboard build started by the server itself (web/prebuild.py)
    history     Kite minute history writes (connectors/kite/history.py)
    warm        chart warm-up (web/bar_store.py)
    atlas       the Forward Atlas map build (intelligence/atlas_publisher.py): below everything, never waited on;
                at each pause point it waits up to 10 s while ingest, foreground or snapshot work is active
                (then takes one more step and waits again at the next point), and gives way to history and warm
                only for ATLAS_BULK_WAIT seconds in total per build, counting only the time when nothing but
                history or warm was active
    trickle     Kite minute history during market hours (heavy_work_paused): below everything, up to 2 s per
                pause point, and nothing else ever waits for it

Only work being computed counts. A request that is waiting (for a shared build, a lane slot, or a lock)
is not counted, so a background build that a request is waiting for is never held up by that request.

A background step waits at a pause point while more urgent work is active, but never longer than its
budget: per pause and per task in total. So nothing starves, and a busy chart can at most slow, never
stop, history or a pre-build. Waits over 10 ms are recorded (perf kind "admission").
"""
from contextlib import contextmanager
from threading import Condition, local
from time import monotonic

from market_pulse.perf import RECORDER

ORDER = ("ingest", "foreground", "snapshot", "history", "warm", "atlas", "trickle")
RANK = {kind: n for n, kind in enumerate(ORDER)}
# Longest single wait, and longest total wait per background task, in seconds. The Atlas build is optional,
# cancellable work: it keeps yielding for its whole life (no total cap), at most 10 s per pause point.
# "trickle": Kite history in market hours (connectors/kite/history.py, 17 Dec 2026), below everything, at most
# 2 s per pause point; nothing waits for it.
BUDGET = {"snapshot": (0.5, 3.0), "history": (2.0, 30.0), "warm": (5.0, 60.0), "atlas": (10.0, float("inf")),
          "trickle": (2.0, float("inf"))}
# Stocks ranked readiness (15 Dec 2026): the Atlas build still yields to a user's request, the live collector and a
# pre-build as before (up to 10 s at each pause point, no total cap), but to bulk catch-up work (minute history, the finished-day rebuild that follows
# every new build, chart warm-up) only for this many seconds in total per build. Before, a build reading about 165
# archive files could wait up to 10 s at each of them while the day store refiled every finished day after a restart,
# so the map stayed unpublished (503) long after Rotation's workspace was ready.
BULK = ("history", "warm")
ATLAS_BULK_WAIT = 60.0


class Admission:
    def __init__(self):
        self.cond = Condition()
        self.active = dict.fromkeys(ORDER, 0)
        self.local = local()
        self.waited = dict.fromkeys(ORDER, 0.0)

    # ---- marking work ---------------------------------------------------------------------------
    @contextmanager
    def working(self, kind):
        """Mark this thread as doing `kind` work (nested marks keep the outer one's place)."""
        with self.cond:
            self.active[kind] += 1
            self.cond.notify_all()      # a waiting build re-reads which work holds it (bulk wait accounting)
        try:
            yield
        finally:
            with self.cond:
                self.active[kind] -= 1
                self.cond.notify_all()

    @contextmanager
    def waiting(self):
        """This thread is blocked (shared build, lane slot, lock): it does not hold back background work."""
        kind = getattr(self.local, "kind", None)
        counted = kind == "foreground"
        if counted:
            with self.cond:
                self.active["foreground"] -= 1
                self.cond.notify_all()
        try:
            yield
        finally:
            if counted:
                with self.cond:
                    self.active["foreground"] += 1
                    self.cond.notify_all()

    @contextmanager
    def request(self):
        """A user's request on this thread."""
        previous = getattr(self.local, "kind", None)
        self.local.kind = "foreground"
        try:
            with self.working("foreground"):
                yield
        finally:
            self.local.kind = previous

    @contextmanager
    def background(self, kind, mark=True):
        """A background task on this thread: pause points inside it yield to more urgent work, and its
        waits count against one total budget. `mark=False` for long tasks (a whole history pass) that mark
        only their short busy parts with working(), so lower work is not held back between them."""
        previous = (getattr(self.local, "kind", None), getattr(self.local, "spent", 0.0),
                    getattr(self.local, "bulk", 0.0))
        self.local.kind, self.local.spent, self.local.bulk = kind, 0.0, 0.0
        try:
            if mark:
                with self.working(kind):
                    yield
            else:
                yield
        finally:
            self.local.kind, self.local.spent, self.local.bulk = previous

    # ---- pause points -----------------------------------------------------------------------------
    def pause(self, kind=None):
        """Wait while more urgent work is active, within the budget. No-op outside a background task."""
        kind = kind or getattr(self.local, "kind", None)
        if kind not in BUDGET:
            return 0.0
        single, total = BUDGET[kind]
        spent = getattr(self.local, "spent", 0.0) if getattr(self.local, "kind", None) == kind else 0.0
        allowed = min(single, total - spent)
        if allowed <= 0:
            return 0.0
        rank = RANK[kind]
        own = getattr(self.local, "kind", None) == kind
        urgent = ORDER[:rank]
        # The Atlas build's bulk budget is charged segment by segment: each stretch of the wait counts as bulk only
        # while nothing but history or warm is active, re-read whenever the active work changes (every mark and
        # unmark notifies). A stretch with ingest, foreground or snapshot work active is never charged.
        capped = kind == "atlas"
        hard = tuple(k for k in urgent if k not in BULK) if capped else urgent
        soft = tuple(k for k in urgent if k in BULK) if capped else ()
        bulk = getattr(self.local, "bulk", 0.0) if own else 0.0
        started = monotonic()
        slept = False
        with self.cond:
            # This task's own mark is not "more urgent" than itself: only kinds ranked above it count.
            while True:
                now = monotonic()
                held = any(self.active[k] for k in hard)
                bulk_only = not held and bulk < ATLAS_BULK_WAIT and any(self.active[k] for k in soft)
                left = allowed - (now - started)
                if bulk_only:
                    left = min(left, ATLAS_BULK_WAIT - bulk)
                if not (held or bulk_only) or left <= 0:
                    break
                self.cond.wait(left)
                slept = True
                if bulk_only:
                    bulk += monotonic() - now
        if not slept:
            return 0.0
        waited = monotonic() - started
        if own:
            self.local.spent = spent + waited
            self.local.bulk = bulk
        if waited > 0.01:
            with self.cond:
                self.waited[kind] += waited
            RECORDER.record("admission", kind, waited)
        return waited

    def state(self):
        with self.cond:
            return {"active": dict(self.active), "waited_s": {k: round(v, 2) for k, v in self.waited.items()}}


ADMISSION = Admission()
