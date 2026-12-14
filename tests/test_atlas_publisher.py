"""Forward Atlas publication off the Rotation step lock (atlas_publisher.Publisher): single flight, latest target
only, cancellable, stale results refused, publication time taken at the swap. Synthetic inputs only.

The pure scheduler tests run anywhere. The engine tests (real Rotation engine on the synthetic NSE fixture) need
the app's DuckDB package and run on the owner's PC."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.admission import Admission  # noqa: E402
from market_pulse.intelligence import atlas, atlas_publisher as ap  # noqa: E402
from test_atlas import IST, Switch, synthetic, target  # noqa: E402

# Each panel ends on the session of the target it is built for (the publisher refuses any other date).
M1, M2, M3 = (synthetic(N=24, seed=1, end=date(2026, 12, 10)), synthetic(N=24, seed=2, end=date(2026, 12, 11)),
              synthetic(N=24, seed=3, end=date(2026, 12, 12)))


class Clock:
    """Wall clock (IST) and monotonic seconds the test moves by hand."""

    def __init__(self):
        self.wall = datetime(2026, 12, 13, 22, 0, tzinfo=IST)
        self.mono = 0.0

    def now(self):
        return self.wall

    def advance(self, seconds):
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds


class ManualSpawn:
    """Builds start only when the test says so, on the test's own thread: deterministic interleavings."""

    def __init__(self):
        self.pending = []

    def __call__(self, job, body):
        self.pending.append((job, body))

    def run(self, i=0):
        job, body = self.pending.pop(i)
        body()
        return job


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.switch = Switch(self.tmp.name)
        self.store = atlas.Store(self.switch.path)
        self.clock = Clock()
        self.spawn = ManualSpawn()
        self.wakes = 0
        self.prepared = []                     # targets the engine-thread part was asked for
        self.computed = []                     # targets whose background part ran
        self.valid = {"ok": True}
        self.inputs = {"2026-12-10": M1, "2026-12-11": M2, "2026-12-12": M3}
        self.pub = ap.Publisher(self.store, clock=self.clock.now, monotonic=lambda: self.clock.mono,
                                spawn=self.spawn, wake=self.wake)

    def tearDown(self):
        self.tmp.cleanup()

    def wake(self):
        self.wakes += 1

    def prepare(self, tgt, fail=None, during=None):
        self.prepared.append(tgt)
        if fail == "snapshot":
            raise RuntimeError("database part failed")
        m = self.inputs[tgt["session"]]

        def run(pause):
            self.computed.append(tgt)
            if during:
                during()
            pause()
            if fail == "build":
                raise RuntimeError("build failed")
            cur = self.store.current
            return atlas.prepare(m, pause=pause, current_key=cur[0] if cur else None)
        return ap.Work(run, lambda: self.valid["ok"], {"snapshot_ms": 1.0})

    def step(self, **kw):
        return self.pub.step(lambda t: self.prepare(t, **kw), self.clock.mono)


class SingleFlight(Base):
    def test_one_build_at_a_time_and_only_the_latest_target_waits(self):
        t1, t2, t3 = target("2026-12-10", 1), target("2026-12-11", 2), target("2026-12-12", 3)
        self.pub.due(t1)
        self.assertEqual(self.step(), "started")
        for _ in range(5):                                   # steps while it runs never start a second build
            self.assertEqual(self.step(), "running")
        self.pub.due(t2)
        self.pub.due(t3)                                     # t2 is superseded before it ever starts
        self.assertEqual(self.step(), "cancelling")
        self.assertEqual(len(self.spawn.pending), 1)
        self.spawn.run()                                     # t1 stops at its first pause point, before any work
        self.assertEqual(self.pub.last, "discarded")
        self.assertEqual(self.computed, [])
        self.assertEqual(self.wakes, 1)                      # the engine is woken to start the pending target
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertEqual(self.pub.last, "published")
        self.assertEqual(self.prepared, [t1, t3])            # t2 never read, never built
        self.assertEqual(self.computed, [t3])
        self.assertTrue(self.store.matches(t3))
        self.assertEqual(self.store.serve()[0], 200)
        self.assertEqual(self.step(), "current")
        self.assertEqual(self.pub.jobs, 2)

    def test_a_late_result_for_an_older_target_is_never_published(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        job, body = self.spawn.pending.pop()
        self.pub.due(t2)
        self.assertTrue(job.cancel.is_set())
        job.cancel = threading.Event()                       # even without the cancel flag, the swap check refuses
        self.pub._finish(job, ap.Work(None), ("ok", atlas.prepare(M1)))
        self.assertEqual(self.pub.last, "discarded")
        self.assertIsNone(self.store.current)
        self.assertEqual(self.store.status["state"], "pending")
        self.assertEqual(self.store.status["target"], t2)

    def test_collision_from_two_threads_starts_one_build(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        go, out = threading.Barrier(8), []

        def tick():
            go.wait()
            out.append(self.step())
        threads = [threading.Thread(target=tick) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(5)
        self.assertEqual(out.count("started"), 1, out)
        self.assertEqual(len(self.spawn.pending), 1)
        self.assertEqual(set(out) - {"started"}, {"running"})


class Reservation(Base):
    def test_a_second_step_during_the_database_part_does_not_start_another_build(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        inner = []

        def prepare(tgt):
            inner.append(self.pub.step(lambda t: self.prepare(t), self.clock.mono))   # re-entrant second step
            return self.prepare(tgt)
        self.assertEqual(self.pub.step(prepare, self.clock.mono), "started")
        self.assertEqual(inner, ["running"])
        self.assertEqual(len(self.spawn.pending), 1)
        self.assertEqual(self.prepared, [t1])


class StaleAndSwitch(Base):
    def test_switch_off_cancels_and_refuses_the_late_result_then_on_rebuilds(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        self.switch.write('{"producer_enabled": false}')
        self.assertEqual(self.step(), "disabled")
        self.spawn.run()                                     # finishes after the switch went off
        self.assertEqual(self.pub.last, "discarded")
        self.assertIsNone(self.store.current)
        code, body = self.store.serve()
        self.assertEqual((code, body["atlas"]["state"]), (503, "disabled"))
        self.switch.write('{"producer_enabled": true}')
        self.assertEqual(self.step(), "started")             # a fresh period: a new build, not the old result
        self.spawn.run()
        self.assertEqual(self.pub.last, "published")
        self.assertEqual(self.store.serve()[0], 200)

    def test_off_and_on_again_while_a_build_runs_still_refuses_that_build(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        old = self.spawn.pending[0][0]
        self.switch.write('{"producer_enabled": false}')
        self.step()
        self.switch.write('{"producer_enabled": true}')
        self.assertEqual(self.step(), "cancelling")          # same target, but an older enabled period
        self.assertTrue(old.cancel.is_set())
        self.spawn.run()
        self.assertEqual(self.pub.last, "discarded")
        self.assertIsNone(self.store.current)
        self.assertEqual(self.store.status["state"], "pending")
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertTrue(self.store.matches(t1))

    def test_switch_off_after_the_build_but_before_the_swap(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step(during=lambda: self.switch.write('{"producer_enabled": false}'))
        self.spawn.run()
        self.assertEqual(self.pub.last, "discarded")
        self.assertIsNone(self.store.current)

    def test_changed_daily_data_or_warm_start_at_the_swap_is_refused_and_backed_off(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        self.valid["ok"] = False
        self.spawn.run()
        self.assertIsNone(self.store.current)
        self.assertEqual(self.store.status["state"], "failed")
        self.assertIn("changed during the build", self.store.status["detail"])
        self.assertEqual(self.step(), "waiting")             # bounded backoff, not an endless rebuild
        self.valid["ok"] = True
        self.clock.advance(60)
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertTrue(self.store.matches(t1))

    def test_disabled_and_stale_states_still_refuse_with_503(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        good = self.store.serve()
        self.assertEqual(good[0], 200)
        self.pub.due(t2)
        code, body = self.store.serve()
        self.assertEqual((code, body["atlas"]["state"]), (503, "pending"))
        self.assertEqual(body["atlas"]["last_good"]["target"], t1)
        self.step(fail="build")
        self.spawn.run()
        code, body = self.store.serve()
        self.assertEqual((code, body["atlas"]["state"]), (503, "stale"))


class FailureAndRetry(Base):
    def test_build_failure_uses_the_existing_bounded_backoff(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step(fail="build")
        self.spawn.run()
        self.assertEqual(self.pub.last, "failed")
        self.assertEqual(self.store.serve()[0], 503)
        self.assertIn("Attempt 1 failed; next try in 60 s.", self.store.status["retry"])
        self.clock.advance(59)
        self.assertEqual(self.step(), "waiting")
        self.clock.advance(1)
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertEqual(self.pub.last, "published")

    def test_database_part_failure_counts_without_starting_a_thread(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.assertEqual(self.step(fail="snapshot"), "failed")
        self.assertEqual(self.spawn.pending, [])
        self.assertEqual(self.store.status["state"], "failed")
        self.assertEqual(self.step(), "waiting")

    def test_backoff_stays_bounded(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        starts = 0
        for _ in range(20_000):
            if self.step(fail="build") == "started":
                starts += 1
                self.spawn.run()
            self.clock.advance(10)
        self.assertEqual(starts, len(atlas.Retry.DELAYS) + 1)
        self.assertEqual(self.pub.last, "gave up")
        self.pub.due(target("2026-12-11", 2))                # new daily data starts again at once
        self.assertEqual(self.step(), "started")

    def test_a_cancel_is_not_a_failure(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        self.pub.due(t2)
        self.spawn.run()
        self.assertEqual(self.pub.retry.attempts, 0)
        self.assertNotIn("retry", self.store.status)

    def test_same_inputs_for_new_daily_data_are_relabelled_without_compute(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-10", 2)   # same session re-published, same inputs
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        body = self.store.serve()[1]
        self.pub.due(t2)
        self.step()
        self.spawn.run()
        self.assertEqual(self.pub.last, "skipped")
        self.assertEqual(self.store.serve(), (200, body))
        self.assertTrue(self.store.matches(t2))


class TargetDate(Base):
    """The served map always ends on its target's session: a build or a relabel for another date is refused."""

    def test_identical_inputs_never_relabel_the_map_for_another_session(self):
        self.inputs["2026-12-11"] = M1                       # same key as the Dec 10 map, but the target is Dec 11
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        self.assertEqual(self.store.serve()[0], 200)
        self.pub.due(t2)
        self.step()
        self.spawn.run()
        self.assertEqual(self.pub.last, "failed")
        code, body = self.store.serve()
        self.assertEqual(code, 503)
        self.assertFalse(self.store.matches(t2))
        st = self.store.status
        self.assertEqual(st["state"], "stale")
        self.assertIn("is for 2026-12-10, not the target session 2026-12-11", st["detail"])
        self.assertEqual(self.store.current[2]["target"], t1)   # the Dec 10 map stays only as a dated record
        self.assertEqual(self.pub.retry.attempts, 1)            # on the bounded backoff, like a failed build

    def test_a_built_map_for_another_session_is_refused(self):
        self.inputs["2026-12-11"] = M1                       # inputs end on Dec 10; nothing published yet
        t2 = target("2026-12-11", 1)
        self.pub.due(t2)
        self.step()
        self.spawn.run()
        self.assertEqual(self.pub.last, "failed")
        self.assertIsNone(self.store.current)
        self.assertEqual(self.store.serve()[0], 503)
        self.assertEqual(self.store.status["state"], "failed")
        self.assertIn("the built map is for 2026-12-10", self.store.status["detail"])

    def test_matching_dates_publish_and_relabel(self):
        t1 = target("2026-12-11", 1)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        self.assertEqual(self.pub.last, "published")
        self.assertEqual(self.store.serve()[0], 200)
        self.assertEqual(self.store.status["last_session"], "2026-12-11")

    def test_date_rule(self):
        built = atlas.prepare(M1)
        skip = atlas.Prepared(built.key, None, {"skipped": True}, skip=True)
        cur = (built.key, b"{}", {**built.meta})
        self.assertIsNone(ap.date_mismatch(built, None, target("2026-12-10", 1)))
        self.assertIsNotNone(ap.date_mismatch(built, None, target("2026-12-11", 1)))
        self.assertIsNone(ap.date_mismatch(skip, cur, target("2026-12-10", 2)))
        self.assertIsNotNone(ap.date_mismatch(skip, cur, target("2026-12-11", 2)))
        self.assertIsNotNone(ap.date_mismatch(skip, None, target("2026-12-10", 2)))   # nothing to relabel
        self.assertIsNotNone(ap.date_mismatch(built, None, None))


class Progress(Base):
    """Readiness and progress while the map for the current target is not ready (candidate 24): queued at the
    daily publication, reading on the engine thread, building on the background thread, gone once ready."""

    def progress(self):
        return self.store.effective_status().get("progress") or {}

    def test_phases_from_the_daily_publication_to_ready(self):
        t1 = target("2026-12-11", 1)
        self.pub.due(t1)
        p = self.progress()
        self.assertEqual((p["phase"], p["target_session"]), ("queued", "2026-12-11"))
        self.assertEqual(p["queued_at"], self.clock.now().isoformat())
        self.assertIn("Waiting for the engine", self.store.effective_status()["detail"])
        seen = []

        def prepare(tgt):
            seen.append(self.progress()["phase"])             # what a status poll sees during the database read
            return self.prepare(tgt)
        self.clock.advance(12)
        self.assertEqual(self.pub.step(prepare, self.clock.mono), "started")
        self.assertEqual(seen, ["reading"])
        p = self.progress()
        self.assertEqual((p["phase"], p["job"], p["snapshot_ms"]), ("building", 1, 1.0))
        self.assertEqual(p["queued_at"], (self.clock.now() - timedelta(seconds=12)).isoformat())
        self.assertEqual(self.store.serve()[0], 503)
        self.assertIn("Building the map for 2026-12-11", self.store.serve()[1]["atlas"]["detail"])
        self.spawn.run()
        self.assertEqual(self.pub.last, "published")
        self.assertNotIn("progress", self.store.status)       # a ready map carries no progress
        self.assertEqual(self.store.serve()[0], 200)

    def test_failure_and_retry_are_reported_without_hiding_the_reason(self):
        self.inputs["2026-12-11"] = M1                        # ends on Dec 10: refused for a Dec 11 target
        t1 = target("2026-12-11", 1)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        st = self.store.effective_status()
        self.assertEqual((st["state"], st["progress"]["phase"]), ("failed", "failed"))
        self.assertIn("not the target session", st["detail"])
        self.assertIn("Attempt 1 failed", st["retry"])

    def test_a_ready_map_and_another_target_are_never_annotated(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        before = dict(self.store.status)
        with self.pub.lock:
            self.pub._progress("building", t1)                # the map for t1 is ready: untouched
            self.pub._progress("building", t2)                # not the store's target: untouched
        self.assertEqual(self.store.status, before)
        self.assertEqual(self.store.serve()[0], 200)

    def test_the_same_target_again_keeps_its_queue_time(self):
        t1 = target("2026-12-11", 1)
        self.pub.due(t1)
        first = self.progress()["queued_at"]
        self.clock.advance(30)
        self.pub.due(dict(t1))
        self.assertEqual(self.progress()["queued_at"], first)

    def test_switched_off_is_not_annotated(self):
        self.switch.write('{"producer_enabled": false}')
        t1 = target("2026-12-11", 1)
        self.pub.due(t1)
        self.assertEqual(self.step(), "disabled")
        self.assertNotIn("progress", self.store.effective_status())


class Shutdown(Base):
    def test_shutdown_cancels_and_refuses_anything_later(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        job = self.spawn.pending[0][0]
        self.pub.shutdown()
        self.assertTrue(job.cancel.is_set())
        self.spawn.run()
        self.assertIsNone(self.store.current)
        self.assertEqual(self.wakes, 0)
        self.assertEqual(self.step(), "closed")
        self.assertEqual(self.spawn.pending, [])

    def test_shutdown_during_the_build_refuses_the_swap(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step(during=lambda: self.pub.shutdown())
        self.spawn.run()
        self.assertIsNone(self.store.current)


class Timestamp(Base):
    def test_published_at_is_the_swap_and_body_and_status_agree(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        started = self.clock.now()
        self.step()
        self.clock.advance(41)                               # the build takes 41 s
        self.spawn.run()
        code, body = self.store.serve()
        self.assertEqual(code, 200)
        payload = json.loads(body)
        swap = started + timedelta(seconds=41)
        self.assertEqual(payload["published_at"], swap.isoformat())
        self.assertEqual(self.store.status["published_at"], swap.isoformat())
        self.assertEqual(self.store.status["build_started_at"], started.isoformat())
        self.assertEqual(self.store.readiness()["published_at"], swap.isoformat())
        self.assertNotIn(atlas.PUBLISHED_AT.encode(), body)

    def test_body_is_byte_identical_to_the_synchronous_publication(self):
        at = datetime(2026, 12, 13, 22, 0, 41, tzinfo=IST)
        ref = atlas.Store(self.switch.path)
        atlas.publish(M1, published_at=at, store=ref, target=target("2026-12-10", 1))
        expected = atlas.encode(atlas.build(M1, published_at=at))
        self.assertEqual(ref.current[1], expected)
        prepared = atlas.prepare(M1)
        self.assertEqual(prepared.body_at(at), expected)
        self.assertEqual(prepared.key, ref.current[0])       # same model version and source fingerprint


class DailyGate(Base):
    """Review item 1: the previous map is refused before new daily data is exposed, with no commit in between."""

    def publish_a(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        self.assertEqual(self.store.serve()[0], 200)
        return t1

    def test_old_map_is_refused_before_the_new_bundle_is_exposed(self):
        self.publish_a()
        seen = []
        got = self.pub.daily_gate(lambda: target("2026-12-11", 2),
                                  lambda: seen.append((self.store.serve()[0], self.store.status["state"])))
        self.assertEqual(got, target("2026-12-11", 2))
        self.assertEqual(seen, [(503, "pending")])
        code, body = self.store.serve()
        self.assertEqual((code, body["atlas"]["last_good"]["target"]), (503, target("2026-12-10", 1)))

    def test_an_in_flight_old_build_cannot_land_after_the_gate(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        job, body = self.spawn.pending.pop()
        self.pub.daily_gate(lambda: target("2026-12-11", 2), lambda: None)
        self.assertTrue(job.cancel.is_set())
        job.cancel = threading.Event()                       # even ignoring the cancel, the target check refuses
        self.pub._finish(job, ap.Work(None), ("ok", atlas.prepare(M1)))
        self.assertIsNone(self.store.current)
        self.assertEqual(self.pub.last, "discarded")

    def test_a_commit_waits_for_the_gate_and_is_then_refused(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        job, _ = self.spawn.pending.pop()
        prepared = atlas.prepare(M1)
        inside, release, finished = threading.Event(), threading.Event(), threading.Event()

        def expose():
            inside.set()
            release.wait(5)

        def finish():
            inside.wait(5)
            self.pub._finish(job, ap.Work(None), ("ok", prepared))
            finished.set()
        gate = threading.Thread(target=lambda: self.pub.daily_gate(lambda: target("2026-12-11", 2), expose))
        worker = threading.Thread(target=finish)
        gate.start()
        worker.start()
        self.assertTrue(inside.wait(5))
        self.assertFalse(finished.wait(0.2))                 # the commit cannot run while the bundle is exposed
        release.set()
        gate.join(5)
        worker.join(5)
        self.assertIsNone(self.store.current)

    def test_atlas_error_in_the_gate_still_exposes_the_bundle_and_holds_the_map(self):
        self.publish_a()
        exposed = []

        def bad():
            raise OSError("stat failed")
        self.assertIsNone(self.pub.daily_gate(bad, lambda: exposed.append(self.store.serve()[0])))
        self.assertEqual(exposed, [503])                     # the daily data still goes out; the old map does not
        self.assertEqual(self.step(), "held")
        self.assertEqual(self.spawn.pending, [])
        self.pub.due(target("2026-12-11", 3))                # the next target releases the hold
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertTrue(self.store.matches(target("2026-12-11", 3)))

    def test_a_daily_error_propagates_after_the_old_map_is_refused(self):
        self.publish_a()

        def boom():
            raise RuntimeError("daily put failed")
        with self.assertRaises(RuntimeError):
            self.pub.daily_gate(lambda: target("2026-12-11", 2), boom)
        self.assertEqual(self.store.serve()[0], 503)
        self.assertFalse(self.pub.lock.locked())


class OneView(Base):
    """Review item 2: matching, body, effective status and last good come from one view."""

    def test_swap_during_the_switch_check_never_pairs_old_bytes_with_the_new_target(self):
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        body_a = self.store.serve()[1]
        self.pub.due(t2)                                     # A stays only as the last good map
        prepared_b = atlas.prepare(M2)
        store, real = self.store, atlas.Store.enabled

        def enabled_with_swap(self_):
            atlas.commit(prepared_b, at=self.clock.now(), store=store, target=t2)   # B lands mid-read
            return real(self_)
        store.enabled = enabled_with_swap.__get__(store)
        try:
            code, body = store.serve()
        finally:
            del store.enabled
        self.assertNotEqual((code, body), (200, body_a))
        self.assertEqual(code, 503)                          # the view read before the swap: A is not current
        code, body = store.serve()
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["source"]["fingerprint"], M2.fingerprint)

    def test_effective_status_and_readiness_follow_the_same_view(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        code, body = self.store.serve()
        payload = json.loads(body)
        st, ready = self.store.effective_status(), self.store.readiness()
        self.assertEqual(st["published_at"], payload["published_at"])
        self.assertEqual(ready["source_fingerprint"], payload["source"]["fingerprint"])


class SpawnFailure(Base):
    """Review item 3: a thread that cannot start fails only the map, on the bounded backoff."""

    def test_spawn_error_clears_the_active_build_and_recovers(self):
        def broken(job, body):
            raise RuntimeError("can't start new thread")
        self.pub.spawn = broken
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.assertEqual(self.step(), "failed")              # returned, not raised: the engine step continues
        self.assertIsNone(self.pub.active)
        self.assertEqual(self.store.status["state"], "failed")
        self.assertIn("Could not start the map build", self.store.status["detail"])
        self.assertEqual(self.step(), "waiting")
        self.pub.spawn = self.spawn
        self.clock.advance(60)
        self.assertEqual(self.step(), "started")
        self.spawn.run()
        self.assertTrue(self.store.matches(t1))


class Identity(Base):
    """Review items 4 and 6: the byte count is the served body's, and the code digest agrees everywhere."""

    def test_bytes_and_code_digest(self):
        t1 = target("2026-12-10", 1)
        self.pub.due(t1)
        self.step()
        self.spawn.run()
        code, body = self.store.serve()
        payload = json.loads(body)
        self.assertEqual(self.store.status["bytes"], len(body))
        digest = atlas.code_version()
        self.assertEqual(payload["model"]["version"], digest)
        self.assertEqual(self.store.status["model_version"], digest)
        self.assertEqual(self.store.readiness()["model_version"], digest)
        self.assertEqual(self.store.status["source_fingerprint"], payload["source"]["fingerprint"])


class Pause(unittest.TestCase):
    def test_cancel_stops_at_the_next_pause_point(self):
        job = ap.Job(1, target("2026-12-10", 1), 0, None)
        job.pause()
        job.cancel.set()
        with self.assertRaises(ap.Cancelled):
            job.pause()

    def test_the_build_pauses_between_kernels_and_blocks(self):
        calls = []
        atlas.prepare(M1, pause=lambda: calls.append(1))
        self.assertGreaterEqual(len(calls), 6)

    def test_prepare_with_a_pause_changes_nothing(self):
        self.assertEqual(atlas.prepare(M2, pause=lambda: None).template, atlas.prepare(M2).template)

    def test_atlas_kind_waits_for_every_other_kind(self):
        adm = Admission()
        for kind in ("ingest", "foreground", "snapshot", "history", "warm"):
            release, waited = threading.Event(), []

            def other():
                with adm.background(kind) if kind not in ("ingest", "foreground") else adm.working(kind):
                    release.wait(5)
            th = threading.Thread(target=other)
            th.start()
            while not adm.state()["active"][kind]:
                time.sleep(0.001)

            def atlas_build():
                with adm.background("atlas"):
                    waited.append(adm.pause())
            b = threading.Thread(target=atlas_build)
            b.start()
            time.sleep(0.15)
            release.set()
            b.join(5)
            th.join(5)
            self.assertGreaterEqual(waited[0], 0.1, kind)

    def test_no_other_kind_waits_for_atlas(self):
        adm = Admission()
        with adm.working("atlas"):
            for kind in ("snapshot", "history", "warm"):
                with adm.background(kind):
                    self.assertEqual(adm.pause(), 0.0)


class BlockedJobAndTick(Base):
    """A real background thread blocked mid-build never holds the tick: the tick takes the step lock and finishes."""

    def test_tick_runs_while_the_build_is_blocked(self):
        step_lock = threading.Lock()
        inside, release = threading.Event(), threading.Event()
        pub = ap.Publisher(self.store, clock=self.clock.now, monotonic=lambda: self.clock.mono, wake=self.wake)
        main = threading.get_ident()
        where = []

        def prepare(tgt):
            where.append(("prepare", threading.get_ident() == main))

            def run(pause):
                where.append(("build", threading.get_ident() == main))
                inside.set()
                release.wait(10)
                pause()
                return atlas.prepare(M1, pause=pause)
            return ap.Work(run)

        pub.due(target("2026-12-10", 1))
        with step_lock:
            self.assertEqual(pub.step(prepare, 0.0), "started")
        self.assertTrue(inside.wait(5))
        ticks = []
        for _ in range(3):                                   # three ticks while the build is stuck
            t0 = time.perf_counter()
            with step_lock:
                ticks.append(pub.step(prepare, 1.0))
            self.assertLess(time.perf_counter() - t0, 0.5)
        self.assertEqual(ticks, ["running"] * 3)
        release.set()
        pub.active and pub.active.thread.join(10)
        self.assertEqual(pub.last, "published")
        self.assertEqual(where, [("prepare", True), ("build", False)])
        self.assertTrue(self.store.matches(target("2026-12-10", 1)))


try:
    import duckdb  # noqa: F401
    HAVE_DB = True
except ImportError:
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the app's DuckDB package")
class EngineOffTheLock(unittest.TestCase):
    """The real engine on the synthetic NSE fixture: the map build runs on its own thread, never inside the step."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "tests"))
        import rotation_fixture as fixture
        from market_pulse.intelligence import api, atlas_warmstart, engine
        self.fixture, self.ws = fixture, atlas_warmstart
        self.tmp = tempfile.TemporaryDirectory()
        self.store = atlas.Store(Switch(self.tmp.name).path)
        self.release, self.inside = threading.Event(), threading.Event()
        self.real = (atlas_warmstart.snapshot, atlas_warmstart.inputs_from)
        self.reads = []
        self.end = None                                      # a test may make the inputs end on another date

        def snapshot(conn, session, **kw):
            self.reads.append(("snapshot", session, threading.current_thread().name))
            return session

        def inputs_from(ev, **kw):
            self.reads.append(("inputs_from", ev, threading.current_thread().name))
            self.inside.set()
            self.release.wait(30)
            kw["pause"]()
            return synthetic(N=24, seed=5, end=self.end or ev), None     # ends on the target session

        atlas_warmstart.snapshot, atlas_warmstart.inputs_from = snapshot, inputs_from
        self.published = api.Published()
        self.eng = engine.Engine(fixture.database(), published=self.published,
                                 clock=lambda: fixture.at(date(2026, 12, 7), 8, 0),
                                 row_reader=fixture.intraday_reader(), atlas_store=self.store)

    def tearDown(self):
        self.release.set()
        self.eng.atlas.shutdown(timeout=10)
        self.ws.snapshot, self.ws.inputs_from = self.real
        self.tmp.cleanup()

    def test_ticks_finish_while_the_build_is_blocked_then_it_publishes(self):
        done = self.eng.step()
        self.assertTrue(done["daily"].startswith("published"), done)
        self.assertEqual(self.eng.atlas.last, "started")
        self.assertTrue(self.inside.wait(10))
        for _ in range(3):
            t0 = time.perf_counter()
            done = self.eng.step()                           # takes the step lock while the build is stuck
            self.assertNotIn("error", done)
            self.assertEqual(self.eng.atlas.last, "running")
            self.assertLess(time.perf_counter() - t0, 10.0)
        self.release.set()
        self.eng.atlas.active.thread.join(30)
        self.assertEqual(self.eng.atlas.last, "published")
        self.assertEqual(self.store.serve()[0], 200)
        names = [r[2] for r in self.reads]
        self.assertEqual(names[0], threading.current_thread().name)     # database part on the stepping thread
        self.assertTrue(names[1].startswith("atlas-publish-"))         # the rest on the build thread
        st = self.store.status
        self.assertEqual(json.loads(self.store.serve()[1])["published_at"], st["published_at"])
        self.assertIn("snapshot_ms", st)

    def test_cold_start_schedules_the_map_before_the_slow_pre_warm_and_intraday(self):
        """Cold start (candidate 24): the map build starts right after the daily publication, while the legacy
        volume-profile pre-warm and the intraday refresh are still held, on the step's own connection."""
        gate, entered, order, eng = threading.Event(), threading.Event(), [], self.eng
        real_profile, real_intraday = eng.warm_profile, eng.intraday

        def slow_profile(*a, **kw):                          # the lengthy pre-warm, held until the build has begun
            order.append(("profile", self.inside.is_set()))
            entered.set()
            gate.wait(30)
            return real_profile(*a, **kw)

        def slow_intraday(conn):
            order.append(("intraday", self.inside.is_set()))
            return real_intraday(conn)
        eng.warm_profile, eng.intraday = slow_profile, slow_intraday
        stepper = threading.Thread(target=lambda: order.append(("done", eng.step())), name="cold-step")
        stepper.start()
        self.assertTrue(self.inside.wait(10), "the map build did not start while the pre-warm was held")
        # The map build runs on its own thread and may begin before the step reaches the pre-warm; wait for both
        # (the pre-warm is still held by `gate`), so the order checked below does not depend on thread timing.
        self.assertTrue(entered.wait(10), "the pre-warm did not start")
        self.assertEqual(order[0][0], "profile")
        self.assertEqual(self.reads[0][0], "snapshot")
        self.assertEqual(self.reads[0][2], "cold-step")                    # same connection, the step's own thread
        self.assertTrue(self.reads[1][2].startswith("atlas-publish-"))     # compute on the background thread
        st = self.store.effective_status()
        self.assertEqual((st["state"], st["progress"]["phase"]), ("pending", "building"))
        gate.set()
        stepper.join(30)
        self.assertFalse(stepper.is_alive())
        self.assertTrue(order[-1][1]["daily"].startswith("published"), order)
        self.assertEqual(eng.atlas.last, "started")          # the end of the step does not run the Atlas share again
        self.assertEqual(self.eng.atlas.jobs, 1)
        self.release.set()
        self.eng.atlas.active.thread.join(30)
        self.assertEqual(self.eng.atlas.last, "published")
        self.assertEqual(self.store.serve()[0], 200)
        self.assertNotIn("progress", self.store.status)

    def test_inputs_ending_on_another_date_are_never_served(self):
        self.end = date(2026, 11, 18)                        # the target is the fixture's latest session
        self.release.set()
        done = self.eng.step()
        self.assertTrue(done["daily"].startswith("published"), done)
        self.eng.atlas.active.thread.join(30)
        self.assertEqual(self.eng.atlas.last, "failed")
        self.assertEqual(self.store.serve()[0], 503)
        self.assertIsNone(self.store.current)
        self.assertIn("end on 2026-11-18, not on the target session", self.store.status["detail"])

    def test_new_daily_data_is_never_exposed_beside_the_old_map(self):
        """Seed map A; publish daily B with a probe at the bundle put and in the post-publication warm."""
        self.release.set()
        self.eng.step()
        job = self.eng.atlas.active
        if job is not None:
            job.thread.join(30)
        self.assertEqual(self.store.serve()[0], 200)
        seen, store, eng = [], self.store, self.eng
        real_put, real_warm = self.published.put, eng.warm

        def put(bundle):
            seen.append(("put", store.serve()[0]))
            real_put(bundle)
            seen.append(("after put", store.serve()[0]))

        def warm(*a, **kw):
            seen.append(("warm", store.serve()[0]))
            return real_warm(*a, **kw)
        self.published.put, eng.warm = put, warm
        self.release.clear()
        self.inside.clear()
        eng.daily_key = None                                 # same session, new daily publication (B)
        done = eng.step()
        self.assertTrue(done["daily"].startswith("published"), done)
        self.assertTrue(seen)
        self.assertTrue(all(code == 503 for _, code in seen), seen)

    def test_stop_cancels_the_running_build(self):
        self.eng.step()
        self.assertTrue(self.inside.wait(10))
        job = self.eng.atlas.active
        self.eng.stop()
        self.release.set()
        job.thread.join(30)
        self.assertEqual(self.eng.atlas.last, "discarded")
        self.assertIsNone(self.store.current)


if __name__ == "__main__":
    unittest.main()
