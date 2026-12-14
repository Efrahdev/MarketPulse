"""Forward Atlas producer: pinned gates, payload rules, causality, the published store and the read-only route.

Runs on numpy alone except the route and engine checks, which need the app's DuckDB (skipped without it).
C05 parity runs only when MP_C05_DIR names a private folder holding accepted_math_inputs.npz, accepted_c05.csv and
identity.csv (never committed): python -m unittest tests.test_atlas
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.intelligence import atlas  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def blob(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def synthetic(T=230, N=48, seed=7, end=None):
    """A deterministic panel: 4 sectors x 2 industries, a market factor, sector factors and idiosyncratic noise.
    end: the last session (weekdays before it); by default the panel runs on weekdays from 1 Jan 2026."""
    rng = np.random.default_rng(seed)
    days, d = [], date(2026, 1, 1)
    if end is not None:
        days, d = [end], end - timedelta(days=1)
        while len(days) < T:
            if d.weekday() < 5:
                days.append(d)
            d -= timedelta(days=1)
        days.reverse()
    while len(days) < T:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    sec_idx = np.arange(N) % 4
    ind_idx = (np.arange(N) // 4) % 2 + 2 * sec_idx
    market = rng.normal(0.0004, 0.011, T)
    sector = rng.normal(0, 0.007, (T, 4))
    drift = rng.normal(0, 0.0008, N)
    ret = market[:, None] * rng.uniform(0.6, 1.4, N) + sector[:, sec_idx] + drift + rng.normal(0, 0.013, (T, N))
    eligible = np.ones((T, N), bool)
    eligible[:5] = False
    eligible[-3:, 0] = False                     # one stock leaves the universe near the end
    sectors = [f"sector:s{g}" for g in range(4)]
    industries = [f"industry:i{g}" for g in range(8)]
    return atlas.from_arrays(days, [f"S{j:02d}" for j in range(N)], ret, eligible,
                             np.broadcast_to(sec_idx, (T, N)), sectors, np.broadcast_to(ind_idx, (T, N)), industries,
                             ["assumed"] * T, {s: s.split(":")[1].upper() for s in sectors}, source="synthetic")


class PinnedGates(unittest.TestCase):
    def test_gate_files_are_byte_identical_to_the_pinned_commit(self):
        for name, sha in atlas.GATES["blobs"].items():
            self.assertEqual(blob(ROOT / "src/market_pulse/intelligence/atlas_pinned" / name), sha, name)


class Payload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = synthetic()
        cls.cells = atlas.compute(cls.m)
        cls.p = atlas.build(cls.m, cls.cells, published_at=datetime(2026, 12, 13, 22, 0, tzinfo=IST))

    def test_json_is_strict_and_versioned(self):
        body = atlas.encode(self.p)
        json.loads(body)                                   # allow_nan=False in encode: no NaN or Infinity
        self.assertEqual(self.p["contract"], atlas.CONTRACT)
        self.assertEqual(len(self.p["model"]["version"]), 64)
        self.assertEqual(self.p["source"]["fingerprint"], self.m.fingerprint)
        self.assertEqual(len(self.p["freezes"]), atlas.FREEZES + atlas.BASELINE)
        self.assertEqual(self.p["baseline"], atlas.BASELINE)
        self.assertTrue(all(f["evidence"] == "reconstructed" for f in self.p["freezes"]))

    def test_rs_x_is_the_one_kernel_on_the_atlas_own_returns_and_eligibility(self):
        """Tracker item 14: the Relative Strength chart's X (x5, x20) comes from the same run as R. Checked against a
        plain loop: equal-weight market of the stocks eligible at the previous close with a valid return, the stock
        counted only when it was itself eligible at the previous close, 100 x the sum of exactly h log differences."""
        m, p = self.m, self.p
        r = np.array(m.returns, dtype=float)
        e = np.asarray(m.eligible, dtype=bool)
        T, N = r.shape
        rel = np.full((T, N), np.nan)
        for t in range(1, T):
            mem = [j for j in range(N) if e[t - 1, j] and np.isfinite(r[t, j]) and r[t, j] > -1]
            if not mem:
                continue
            bench = sum(r[t, j] for j in mem) / len(mem)
            for j in mem:
                rel[t, j] = math.log1p(r[t, j]) - math.log1p(bench)
        col = {c: i for i, c in enumerate(p["columns"])}
        rows = range(T - len(p["freezes"]), T)
        checked = 0
        for j, sym in enumerate(m.symbols):
            seq = p["cells"].get(str(sym))
            if seq is None:
                continue
            for k, t in enumerate(rows):
                for h in (5, 20):
                    w = rel[t - h + 1:t + 1, j] if t - h + 1 >= 0 else np.array([np.nan])
                    want = 100 * float(w.sum()) if len(w) == h and np.isfinite(w).all() else None
                    got = seq[k][col[f"x{h}"]]
                    self.assertEqual(got is None, want is None, (sym, t, h))
                    if want is not None:
                        self.assertAlmostEqual(got, want, places=5)
                        checked += 1
        self.assertGreater(checked, 500)
        # a sector's X is the median over the same eligible members as its R
        k = len(p["freezes"]) - 1
        for g, pts in p["sector_points"].items():
            el = [seq[k] for seq in p["cells"].values() if seq[k][col["sector"]] == g and seq[k][col["eligible"]]]
            for h in (5, 20):
                xs = [c[col[f"x{h}"]] for c in el if c[col[f"x{h}"]] is not None]
                self.assertEqual(pts[k][f"x{h}k"], len(xs))
                if xs:
                    self.assertAlmostEqual(pts[k][f"x{h}"], float(np.median(xs)), places=5)

    def test_coordinates_only_where_the_gate_state_is_known(self):
        st = self.p["states"]
        n_known = 0
        for seq in self.p["cells"].values():
            for c in seq:
                self.assertEqual(c[0] is not None, st[c[2]] in atlas.KNOWN)
                self.assertEqual(c[1] is not None, st[c[3]] in atlas.KNOWN)
                n_known += c[0] is not None and c[1] is not None
        self.assertGreater(n_known, 0, "fixture should produce some paired cells")

    def test_stage_is_the_gate_not_the_sign(self):
        L, R, _ = self.cells
        T = len(self.m.sessions)
        rows = range(T - atlas.FREEZES - atlas.BASELINE, T)
        sign_mismatch = 0
        for t in rows:
            for j in range(len(self.m.symbols)):
                ls, rs = str(L.state[t, j]), str(R.state[t, j])
                if ls in atlas.KNOWN and rs in atlas.KNOWN:
                    q = atlas.stage(ls, rs)
                    sign_mismatch += q != atlas.quad(float(L.score[t, j]), float(R.score[t, j]))
        self.assertGreater(sign_mismatch, 0, "raw L>0 must not be read as L+ (fixture shows the difference)")

    def test_sector_medians_filter_nulls_per_axis_and_report_coverage(self):
        full = atlas.build(self.m, self.cells, digits=None)          # verification precision
        k = len(self.p["freezes"]) - 1
        for g, pts in full["sector_points"].items():
            el = [s[k] for s in full["cells"].values() if s[k][4] == g and s[k][5]]
            pt = pts[k]
            self.assertEqual(pt["L"], atlas.median([c[0] for c in el]))
            self.assertEqual(pt["R"], atlas.median([c[1] for c in el]))
            pub = self.p["sector_points"][g][k]                       # published: rounded only after the median
            for ax in ("L", "R"):
                self.assertEqual(pub[ax] is None, pt[ax] is None)
                if pt[ax] is not None:
                    self.assertEqual(pub[ax], round(pt[ax], atlas.DIGITS))
            self.assertEqual(pub["q"], pt["q"])
            self.assertEqual(pt["q"], atlas.quad(pt["L"], pt["R"]))
            self.assertEqual(pt["elig"], len(el))
            self.assertEqual(pt["lk"], sum(c[0] is not None for c in el))
            self.assertEqual(pt["rk"], sum(c[1] is not None for c in el))
            self.assertEqual(pt["pk"], sum(c[0] is not None and c[1] is not None for c in el))
            self.assertEqual(sum(pt["mix"].values()), pt["elig"])

    def test_median_rule(self):
        self.assertIsNone(atlas.median([None, None]))
        self.assertEqual(atlas.median([3, None, 1]), 2)
        self.assertEqual(atlas.median([5, 1, 3]), 3)

    def test_later_inputs_do_not_change_earlier_freezes(self):
        T = len(self.m.sessions)
        rng = np.random.default_rng(1)
        for cut in (T - 9, T - 3):
            ret = self.m.returns.copy()
            el = self.m.eligible.copy()
            ret[cut + 1:] = rng.normal(0, 0.05, ret[cut + 1:].shape)
            el[cut + 1:] = rng.random(el[cut + 1:].shape) > 0.4
            m2 = atlas.MathInputs(self.m.sessions, self.m.symbols, ret, el, self.m.sector, self.m.industry,
                                  self.m.provenance, self.m.sector_names, "perturbed", "x")
            L2, R2, _ = atlas.compute(m2)
            L, R, _ = self.cells
            s = slice(0, cut + 1)
            np.testing.assert_array_equal(L.state[s], L2.state[s])
            np.testing.assert_array_equal(R.state[s], R2.state[s])
            np.testing.assert_array_equal(L.score[s], L2.score[s])
            np.testing.assert_array_equal(R.score[s], R2.score[s])


class PublishedStore(unittest.TestCase):
    def test_publish_swaps_in_whole_and_skips_unchanged_inputs(self):
        m = synthetic(N=32, seed=3)
        store = atlas.Store()
        self.assertIsNone(store.current)
        at = datetime(2026, 12, 13, 22, 0, tzinfo=IST)
        meta = atlas.publish(m, published_at=at, store=store, effective=lambda d: datetime(
            d.year, d.month, d.day, 9, 15, tzinfo=IST) + timedelta(days=1))
        self.assertEqual(store.status["state"], "ready")
        self.assertEqual(meta["source_fingerprint"], m.fingerprint)
        body = store.current[1]
        p = json.loads(body)
        self.assertTrue(all(f["effective"].endswith("09:15:00+05:30") for f in p["freezes"]))
        self.assertEqual(atlas.publish(m, published_at=at, store=store), {"skipped": True})
        self.assertIs(store.current[1], body)
        store.fail("boom")
        self.assertEqual(store.status["state"], "stale")
        self.assertIs(store.current[1], body)          # a failed rebuild keeps the last good map

    def test_switch_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "atlas.json"
            self.assertFalse(atlas.producer_enabled(f))
            f.write_text('{"producer_enabled": false}')
            self.assertFalse(atlas.producer_enabled(f))
            f.write_text('{"producer_enabled": true}')
            self.assertTrue(atlas.producer_enabled(f))


try:
    import duckdb  # noqa: F401
    HAVE_DB = True
except ImportError:
    HAVE_DB = False


class Switch:
    """A private config/atlas.json in a temporary folder; each write moves its mtime so the store re-reads it."""

    def __init__(self, d, text='{"producer_enabled": true}'):
        self.path, self.tick = Path(d) / "atlas.json", 1_700_000_000_000_000_000
        self.write(text)

    def write(self, text):
        if text is None:
            self.path.unlink(missing_ok=True)
            return
        self.path.write_text(text, encoding="utf-8")
        self.tick += 1_000_000_000
        os.utime(self.path, ns=(self.tick, self.tick))


def target(session, generation):
    return {"session": session, "daily_generation": generation}


class ServeOnlyCurrent(unittest.TestCase):
    """A request sees the map only when it is ready for the current daily data with the switch on (atlas.Store)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.switch = Switch(self.tmp.name)
        self.store = atlas.Store(self.switch.path)
        self.at = datetime(2026, 12, 13, 22, 0, tzinfo=IST)

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self, m, tgt):
        self.store.expect(tgt)
        return atlas.publish(m, published_at=self.at, store=self.store, target=tgt)

    def refused(self, state):
        code, body = self.store.serve()
        self.assertEqual(code, 503)
        self.assertIsInstance(body, dict)
        self.assertEqual(body["atlas"]["state"], state, body)
        return body["atlas"]

    def test_nothing_published(self):
        self.assertEqual(self.store.serve()[0], 503)
        self.store.expect(target("2026-12-10", 1))
        self.refused("pending")

    def test_failure_after_a_good_map_is_refused_and_dated(self):
        m = synthetic(N=24, seed=1)
        self.publish(m, target("2026-12-10", 1))
        code, good = self.store.serve()
        self.assertEqual(code, 200)
        self.store.expect(target("2026-12-11", 2))            # next session's daily data is live
        st = self.refused("pending")
        self.assertEqual(st["last_good"]["target"], target("2026-12-10", 1))
        self.store.fail("RuntimeError: boom")
        st = self.refused("stale")
        self.assertEqual(st["last_good"]["last_session"], str(m.sessions[-1]))
        self.assertIn("boom", st["detail"])
        self.assertIs(self.store.current[1], good)            # kept as a dated record, never served as current

    def test_first_publication_failure(self):
        self.store.expect(target("2026-12-11", 1))
        self.store.fail("OSError: locked")
        st = self.refused("failed")
        self.assertIsNone(st["last_good"])

    def test_recovery_serves_the_new_bytes(self):
        self.publish(synthetic(N=24, seed=1), target("2026-12-10", 1))
        old = self.store.serve()[1]
        self.store.expect(target("2026-12-11", 2))
        self.store.fail("boom")
        self.publish(synthetic(N=24, seed=2), target("2026-12-11", 2))
        code, new = self.store.serve()
        self.assertEqual(code, 200)
        self.assertNotEqual(new, old)
        self.assertEqual(self.store.status["target"], target("2026-12-11", 2))

    def test_disabled_or_malformed_switch_fails_closed_after_a_good_map(self):
        self.publish(synthetic(N=24, seed=1), target("2026-12-10", 1))
        self.assertEqual(self.store.serve()[0], 200)
        for text in ('{"producer_enabled": false}', '{"producer_enabled": "true"}', '{"producer_enabled": 1}',
                     "[true]", "{not json", "", None):
            self.switch.write(text)
            st = self.refused("disabled")
            self.assertIsNotNone(st["last_good"])
        self.switch.write('{"producer_enabled": true}')
        self.assertEqual(self.store.serve()[0], 200)          # same map, same target, switch back on

    def test_status_route_reports_the_effective_state(self):
        self.publish(synthetic(N=24, seed=1), target("2026-12-10", 1))
        self.assertEqual(self.store.effective_status()["state"], "ready")
        self.switch.write('{"producer_enabled": false}')
        self.assertEqual(self.store.status["state"], "ready")          # the engine has not stepped yet
        self.assertEqual(self.store.effective_status()["state"], "disabled")

    def test_readiness_on_the_version_tick_is_small_and_follows_the_effective_state(self):
        self.assertEqual(self.store.readiness()["state"], self.store.effective_status()["state"])
        self.publish(synthetic(N=24, seed=1), target("2026-12-10", 1))
        r = self.store.readiness()
        self.assertEqual(r["state"], "ready")
        self.assertEqual(r["source_fingerprint"], self.store.status["source_fingerprint"])
        self.assertNotIn("target", r)
        self.assertLess(len(json.dumps(r)), 600)
        self.switch.write('{"producer_enabled": false}')
        r = self.store.readiness()
        self.assertEqual(r["state"], "disabled")
        self.assertEqual(set(r["last_good"]), {"last_session", "published_at"})

    def test_a_status_that_does_not_name_its_map_is_refused(self):
        self.publish(synthetic(N=24, seed=1), target("2026-12-10", 1))
        self.store.note(source_fingerprint="something-else")
        self.refused("pending")

    def test_same_inputs_for_new_daily_data_are_relabelled_without_compute(self):
        m = synthetic(N=24, seed=1)
        self.publish(m, target("2026-12-10", 1))
        body = self.store.serve()[1]
        self.store.expect(target("2026-12-10", 2))            # e.g. a delivery revision that leaves the map inputs alone
        self.refused("pending")
        self.assertEqual(atlas.publish(m, published_at=self.at, store=self.store, target=target("2026-12-10", 2)),
                         {"skipped": True})
        self.assertEqual(self.store.serve(), (200, body))


class RetryPolicy(unittest.TestCase):
    """atlas.Retry: the map has its own target and a bounded backoff, independent of the daily key."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.switch = Switch(self.tmp.name)
        self.store = atlas.Store(self.switch.path)
        self.retry = atlas.Retry(self.store)
        self.calls = []
        self.fail_next = 0
        self.inputs = {"2026-12-10": synthetic(N=24, seed=1), "2026-12-11": synthetic(N=24, seed=2)}

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, tgt):
        self.calls.append(tgt)
        if self.fail_next:
            self.fail_next -= 1
            self.store.fail("RuntimeError: transient")
            return None
        return atlas.publish(self.inputs[tgt["session"]], published_at=datetime(2026, 12, 13, 22, tzinfo=IST),
                             store=self.store, target=tgt)

    def step(self, now):
        return self.retry.step(self.run_, now)

    def test_first_failure_then_success_on_the_same_target(self):
        t = target("2026-12-10", 1)
        self.retry.due(t)
        self.fail_next = 1
        self.assertEqual(self.step(0), "failed")
        self.assertEqual(self.store.serve()[0], 503)
        self.assertEqual(self.step(30), "waiting")             # inside the first delay: no read, no compute
        self.assertEqual(self.step(59), "waiting")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.step(60), "published")
        self.assertEqual(self.store.serve()[0], 200)
        for now in (61, 600, 10_000):                          # unchanged and published: nothing runs again
            self.assertEqual(self.step(now), "current")
        self.assertEqual(len(self.calls), 2)

    def test_failed_correction_keeps_refusing_until_it_recovers(self):
        self.retry.due(target("2026-12-10", 1))
        self.assertEqual(self.step(0), "published")
        good = self.store.serve()[1]
        self.retry.due(target("2026-12-11", 2))                # corrected or newer daily data
        self.fail_next = 2
        self.assertEqual(self.step(1), "failed")
        st = self.store.serve()[1]["atlas"]
        self.assertEqual((st["state"], st["last_good"]["target"]), ("stale", target("2026-12-10", 1)))
        self.assertEqual(self.step(61), "failed")
        self.assertEqual(self.step(100), "waiting")            # second delay is 120 s
        self.assertEqual(self.step(181), "published")
        code, body = self.store.serve()
        self.assertEqual(code, 200)
        self.assertNotEqual(body, good)
        self.assertEqual(len(self.calls), 4)

    def test_backoff_is_bounded(self):
        self.retry.due(target("2026-12-10", 1))
        self.fail_next = 100
        now, outcomes = 0.0, []
        for _ in range(20_000):                                # ~2.3 days of 10-second steps
            outcomes.append(self.step(now))
            now += 10
        self.assertEqual(len(self.calls), len(atlas.Retry.DELAYS) + 1)
        self.assertEqual(outcomes[-1], "gave up")
        self.assertIn("Stopped after", self.store.status["retry"])
        self.retry.due(target("2026-12-11", 2))                # new daily data starts again at once
        self.fail_next = 0
        self.assertEqual(self.step(now), "published")

    def test_switch_off_then_on(self):
        self.retry.due(target("2026-12-10", 1))
        self.assertEqual(self.step(0), "published")
        self.switch.write('{"producer_enabled": false}')
        self.assertEqual(self.step(1), "disabled")
        self.assertEqual(self.store.serve()[1]["atlas"]["state"], "disabled")
        self.switch.write('{"producer_enabled": true}')
        self.assertEqual(self.step(2), "current")              # same map for the same target: no recompute
        self.assertEqual(self.store.serve()[0], 200)
        self.assertEqual(len(self.calls), 1)

    def test_due_is_idempotent_for_the_same_target(self):
        t = target("2026-12-10", 1)
        self.retry.due(t)
        self.fail_next = 1
        self.step(0)
        self.retry.due(dict(t))                                # the same daily data again does not reset the backoff
        self.assertEqual(self.step(5), "waiting")


try:
    import duckdb  # noqa: F401
    HAVE_DB = True
except ImportError:
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the app's DuckDB package")
class Route(unittest.TestCase):
    def test_route_reads_only_the_published_bytes(self):
        import tempfile
        from market_pulse.intelligence import api
        with tempfile.TemporaryDirectory() as d:
            store = atlas.Store(Switch(d).path)
            code, body = api.atlas_reply(["atlas"], store)
            self.assertEqual(code, 503)
            t = target("2026-12-10", 1)
            store.expect(t)
            store.put(("v", "f"), b'{"contract":"x"}', {"model_version": "v", "source_fingerprint": "f"}, t)
            self.assertEqual(api.atlas_reply(["atlas"], store), (200, b'{"contract":"x"}'))
            code, body = api.atlas_reply(["atlas", "status"], store)
            self.assertEqual((code, json.loads(body)["atlas"]["state"]), (200, "ready"))
            self.assertEqual(api.atlas_reply(["atlas", "nope"], store)[0], 404)
            store.expect(target("2026-12-11", 2))
            store.fail("boom")
            code, body = api.atlas_reply(["atlas"], store)
            self.assertEqual((code, json.loads(body)["atlas"]["state"]), (503, "stale"))


@unittest.skipUnless(HAVE_DB, "needs the app's DuckDB package")
class EngineRetry(unittest.TestCase):
    """The real engine on the synthetic NSE fixture: a transient producer failure is retried on its own backoff,
    without rebuilding the daily publication, and an unchanged published map is never read or computed again.
    The build runs off the step (atlas_publisher); here it is run by hand right after each step that starts it."""

    def test_failure_once_then_success_on_the_same_daily_key(self):
        import tempfile
        sys.path.insert(0, str(ROOT / "tests"))
        import rotation_fixture as fixture
        from market_pulse.intelligence import api, atlas_warmstart, engine
        reads, builds = [], []

        def fake_snapshot(conn, session, **kw):
            reads.append(session)
            return session

        def fake_inputs_from(ev, **kw):
            if len(reads) == 1:
                raise RuntimeError("transient read failure")
            return synthetic(N=24, seed=5, end=ev), None          # ends on the target session

        def spawn(job, body):
            builds.append(body)

        real = (atlas_warmstart.snapshot, atlas_warmstart.inputs_from)
        atlas_warmstart.snapshot, atlas_warmstart.inputs_from = fake_snapshot, fake_inputs_from
        try:
            with tempfile.TemporaryDirectory() as d:
                store = atlas.Store(Switch(d).path)
                published = api.Published()
                eng = engine.Engine(fixture.database(), published=published,
                                    clock=lambda: fixture.at(date(2026, 12, 7), 8, 0),
                                    row_reader=fixture.intraday_reader(), atlas_store=store, atlas_spawn=spawn)
                clock = {"t": 0.0}
                eng.monotonic = lambda: clock["t"]
                done = eng.step()
                self.assertTrue(done["daily"].startswith("published"), done)
                self.assertEqual(eng.atlas.last, "started")
                builds.pop()()
                self.assertEqual(eng.atlas.last, "failed")
                self.assertEqual(store.serve()[0], 503)
                generation = published.generation
                clock["t"] = 30
                self.assertEqual(eng.step()["daily"], "unchanged")
                self.assertEqual(eng.atlas.last, "waiting")
                clock["t"] = 61
                self.assertEqual(eng.step()["daily"], "unchanged")   # the daily publication is not rebuilt
                self.assertEqual(eng.atlas.last, "started")
                builds.pop()()
                self.assertEqual(eng.atlas.last, "published")
                self.assertEqual(store.serve()[0], 200)
                self.assertEqual(store.status["target"]["session"], fixture.END.isoformat())
                for t in (62, 600, 5000):
                    clock["t"] = t
                    eng.step()
                    self.assertEqual(eng.atlas.last, "current")
                self.assertEqual(len(reads), 2)                       # no read or compute on unchanged success
                self.assertEqual(builds, [])
                self.assertEqual(published.generation, generation)
        finally:
            atlas_warmstart.snapshot, atlas_warmstart.inputs_from = real


C05 = os.environ.get("MP_C05_DIR")


class OracleCompare(unittest.TestCase):
    """scripts/atlas_oracle_compare.py on an oracle-shaped file made from a synthetic payload (no real data)."""

    def run_compare(self, oracle, payload):
        import contextlib, hashlib, importlib.util, io, tempfile
        spec = importlib.util.spec_from_file_location("atlas_oracle_compare", ROOT / "scripts/atlas_oracle_compare.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "e.json").write_text(json.dumps(oracle))
            (d / "p.json").write_text(json.dumps(payload))
            sha = hashlib.sha256((d / "e.json").read_bytes()).hexdigest()
            (d / "r.json").write_text(json.dumps({"evidence_sha256": sha}))
            with contextlib.redirect_stdout(io.StringIO()):
                return mod.main(["--evidence", str(d / "e.json"), "--receipt", str(d / "r.json"),
                                 "--payload", str(d / "p.json"), "--tol", "1e-12"])

    def test_match_then_mismatch(self):
        m = synthetic()
        p = atlas.build(m, digits=None)
        names = {"lead": "leadership_both_positive", "emer": "emerging", "frag": "leader_only",
                 "none": "neither", "unk": "unknown"}
        days = []
        for k, f in enumerate(p["freezes"][-3:], start=len(p["freezes"]) - 3):
            pts = {g: v[k] for g, v in p["sector_points"].items()}
            secs = [{"sector_id": g, "eligible": q["elig"], "l_known": q["lk"], "r_known": q["rk"],
                     "paired": q["pk"], "stage_counts": {names[x]: q["mix"][x] for x in names},
                     "x_h40_supported_median": q["R"], "y_h20_known_median": q["L"],
                     "plottable": q["L"] is not None and q["R"] is not None,
                     "missing_reasons": ([] if q["R"] is not None else ["no_supported_R"])
                     + ([] if q["L"] is not None else ["no_qualified_L"])} for g, q in pts.items()]
            days.append({"session": f["session"], "eligible": sum(q["elig"] for q in pts.values()),
                         "l_known": sum(q["lk"] for q in pts.values()), "r_known": sum(q["rk"] for q in pts.values()),
                         "paired": sum(q["pk"] for q in pts.values()),
                         "plotted": sum(x["plottable"] for x in secs),
                         "stage_counts": {names[x]: sum(q["mix"][x] for q in pts.values()) for x in names},
                         "sectors": secs})
        days.append(dict(days[-1], session="2099-01-01"))       # a date the candidate lacks: listed, not compared
        oracle = {"ten_daily_observations": days}
        self.assertEqual(self.run_compare(oracle, p), 0)
        sec = next(x for x in days[0]["sectors"] if x["x_h40_supported_median"] is not None)
        sec["x_h40_supported_median"] += 1e-9
        self.assertEqual(self.run_compare(oracle, p), 1)
        sec["x_h40_supported_median"] -= 1e-9
        days[1]["stage_counts"]["unknown"] += 1
        self.assertEqual(self.run_compare(oracle, p), 1)


@unittest.skipUnless(C05, "set MP_C05_DIR to the private C05 package folder to run state/value parity")
class C05Parity(unittest.TestCase):
    def test_every_cell_matches_the_accepted_reference(self):
        d = Path(C05)
        z = np.load(d / "accepted_math_inputs.npz", allow_pickle=False)
        m = atlas.from_arrays(z["sessions"], z["symbols"], z["returns"], z["eligible"], z["sector_codes"],
                              z["sector_ids"], z["industry_codes"], z["industry_ids"], z["provenance"])
        L, R, LN = atlas.compute(m)
        with open(d / "identity.csv", newline="") as f:
            col = {r["security_id"]: int(r["column"]) for r in csv.DictReader(f)}
        row = {s.isoformat(): t for t, s in enumerate(m.sessions)}
        txt = lambda v: "" if v is None else str(v)
        num = lambda v: (lambda x: x if math.isfinite(x) else None)(float(v)) if v not in ("", None) else None
        n = 0
        with open(d / "accepted_c05.csv", newline="") as f:
            for c in csv.DictReader(f):
                t, j = row[c["session"]], col[c["security_id"]]
                n += 1
                self.assertEqual((c["eligible"] == "true"), bool(m.eligible[t, j]))
                for k, arr in (("l_state", L.state), ("r_state", R.state), ("l_reason", L.reason),
                               ("r_reason", R.reason), ("category", LN.category)):
                    self.assertEqual(c[k], txt(arr[t, j]), (k, c["session"], c["security_id"]))
                for k, arr in (("l_score", L.score), ("r_score", R.score), ("r_diagnostic", R.diagnostic)):
                    a, b = num(c[k]), num(arr[t, j])
                    self.assertEqual(a is None, b is None or not math.isfinite(b), k)
                    if a is not None:
                        self.assertAlmostEqual(a, float(b), delta=1e-12)
        self.assertEqual(n, 50380)


class UiFixture(unittest.TestCase):
    """tests/fixtures/atlas_synthetic_payload.json (used by tests/atlas.test.mjs) is this producer's own output for the
    synthetic panel, so the browser tests read exactly what the server publishes. Regenerate with:
    python -B tests/test_atlas.py --write-fixture"""

    def test_fixture_is_the_producer_output(self):
        want = ui_fixture()
        got = json.loads((ROOT / "tests/fixtures/atlas_synthetic_payload.json").read_text(encoding="utf-8"))
        self.assertEqual(got, want)


def ui_fixture():
    from market_pulse.intelligence import atlas_inputs
    p = atlas.build(synthetic(), published_at=datetime(2026, 12, 13, 22, 0, tzinfo=IST),
                    effective=atlas_inputs.effective_time)
    p["model"]["version"] = "synthetic-fixture"      # the code hash changes with every edit; not part of the UI contract
    return json.loads(atlas.encode(p))


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-fixture"]:
        (ROOT / "tests/fixtures/atlas_synthetic_payload.json").write_text(
            json.dumps(ui_fixture(), separators=(",", ":"), allow_nan=False), encoding="utf-8")
    else:
        unittest.main()
