"""Share serialized replies and cap concurrent analytical queries per server."""
from collections import OrderedDict
from concurrent.futures import Future
from threading import BoundedSemaphore, Lock
from time import monotonic

from market_pulse.admission import ADMISSION
from market_pulse.perf import note, stage


class ReadBusy(Exception):
    pass


# Seconds a build waits for its lane before the request is answered "busy" (503). An earlier day picked in the date
# menu has its own lane and waits its turn: it is built once and then kept on disk (day_store.py).
LANE_WAIT = {"past": 120}
# One stock's own reads (/api/daily, /api/oic, /api/oic_daily, /api/card: the stock card) have their own lane: before
# 15 Dec 2026 they shared the one "dashboard" slot with today's market-wide board and queued behind its builds.
STOCK_LANE_SLOTS = 3


class SharedReads:
    def __init__(self, max_bytes=64 * 1024 * 1024, max_entries=96):
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.size = 0
        self.replies = OrderedDict()
        self.pending = {}
        self.waiters = 0
        self.lock = Lock()
        self.generation = 0
        self.slots = {name: BoundedSemaphore(count) for name, count in
                      {"navigation": 3, "price": 1, "chart": 1, "scan": 1, "eod": 1, "overview": 1, "dashboard": 1,
                       "setup": 1, "past": 1, "stock": STOCK_LANE_SLOTS}.items()}

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.replies.clear()
            self.size = 0

    def get(self, key, lane, ttl, build):
        with self.lock:
            key = (self.generation, key)
            hit = self.replies.get(key)
            if hit and hit[0] > monotonic():
                self.replies.move_to_end(key)
                note("cache", "hit")
                return hit[1]
            if hit:
                self.size -= len(self.replies.pop(key)[1])
            future = self.pending.get(key)
            owner = future is None
            if owner:
                # A chart and a market-wide calculation can run independently.
                # Keep a separate slot for small reads needed for navigation.
                if sum(active_lane == lane for active_lane, _ in self.pending.values()) >= 5:
                    raise ReadBusy
                result = Future()
                self.pending[key] = (lane, result)
            else:
                if self.waiters >= 12:
                    raise ReadBusy
                self.waiters += 1
                _, result = future
        if not owner:
            note("cache", "shared")
            try:
                with stage("wait"), ADMISSION.waiting():
                    return result.result(timeout=max(20, LANE_WAIT.get(lane, 0)))
            except TimeoutError as exc:
                raise ReadBusy from exc
            finally:
                with self.lock:
                    self.waiters -= 1
        try:
            note("cache", "built")
            slot = self.slots[lane]
            with stage("wait"), ADMISSION.waiting():
                acquired = slot.acquire(timeout=LANE_WAIT.get(lane, 8))
            if not acquired:
                raise ReadBusy
            try:
                body = build()
            finally:
                slot.release()
            with self.lock:
                if key[0] == self.generation and len(body) <= self.max_bytes:
                    self.replies[key] = (monotonic() + ttl, body)
                    self.size += len(body)
                    while self.size > self.max_bytes or len(self.replies) > self.max_entries:
                        self.size -= len(self.replies.popitem(last=False)[1][1])
            result.set_result(body)
            return body
        except BaseException as exc:
            result.set_exception(exc)
            raise
        finally:
            with self.lock:
                del self.pending[key]


class SharedBuilds:
    """A few recent built objects, each built once even when several requests ask at the same time.

    The stock card asks /api/daily, /api/oic and /api/card for one stock together; each reply used to build the same
    DashboardData (100 sessions of that stock's minutes) on its own. Keyed by what the object is built from (the same
    inputs as the reply cache), so a kept object is exactly as fresh as a kept reply."""

    def __init__(self, max_entries=6):
        self.max_entries = max_entries
        self.kept = OrderedDict()
        self.pending = {}
        self.lock = Lock()
        self.generation = 0

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.kept.clear()

    def get(self, key, build):
        with self.lock:
            key = (self.generation, key)
            if key in self.kept:
                self.kept.move_to_end(key)
                note("stock_data", "kept")
                return self.kept[key]
            future = self.pending.get(key)
            owner = future is None
            if owner:
                future = self.pending[key] = Future()
        if not owner:
            note("stock_data", "shared")
            with stage("wait"), ADMISSION.waiting():
                return future.result(timeout=60)
        note("stock_data", "built")
        try:
            value = build()
        except BaseException as exc:
            with self.lock:
                del self.pending[key]
            future.set_exception(exc)
            raise
        with self.lock:
            del self.pending[key]
            if key[0] == self.generation:
                self.kept[key] = value
                while len(self.kept) > self.max_entries:
                    self.kept.popitem(last=False)
        future.set_result(value)
        return value
