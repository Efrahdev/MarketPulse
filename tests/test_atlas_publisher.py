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

M1, M2, M3 = synthetic(N=24, seed=1), synthetic(N=24, seed=2), synthetic(N=24, seed=3)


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
        self.inputs["2026-12-11"] = M1
        t1, t2 = target("2026-12-10", 1), target("2026-12-11", 2)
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

        def snapshot(conn, session, **kw):
            self.reads.append(("snapshot", session, threading.current_thread().name))
            return session

        def inputs_from(ev, **kw):
            self.reads.append(("inputs_from", ev, threading.current_thread().name))
            self.inside.set()
            self.release.wait(30)
            kw["pause"]()
            return synthetic(N=24, seed=5), None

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
