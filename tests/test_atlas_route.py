"""Forward Atlas routes served from the validated offline view (atlas_route), behind the default-off control.

Synthetic inputs only. Covers: default off; the trusted daily pin (independent of the view's metadata); a pin older
than the daily gate never promoted; the prior view withdrawn before a newer or changed same-day daily is exposed;
disabled, missing, wrong, stale, future, corrupt, mismatched and superseded all refused; disable, rollback and
recovery through the packaged control; memory-only readiness and status; the old in-process producer's compute,
warm-start and database calls forbidden throughout. The engine and api.handle tests need DuckDB (owner's PC)."""
from __future__ import annotations

from datetime import timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))

from market_pulse.intelligence import atlas, atlas_offline as off, atlas_route, atlas_view  # noqa: E402
from test_atlas_offline import AT, M1, M2, clone_view, expected, pins_of  # noqa: E402
import atlas_view_control  # noqa: E402

import importlib.util
HAVE_DB = importlib.util.find_spec("duckdb") is not None

SESSION = off.target_of(M1)["as_of_session"]


def forbid_old_producer():
    """Patches that fail the test if the in-process producer, the warm-start or an Atlas database read runs."""
    from market_pulse.intelligence import atlas_inputs, atlas_publisher, atlas_warmstart
    trap = mock.Mock(side_effect=AssertionError("in-process Atlas producer, warm-start or database read"))
    ps = [mock.patch.object(atlas, n, trap) for n in ("compute", "prepare", "build", "publish", "from_arrays")]
    ps += [mock.patch.object(atlas_warmstart, n, trap) for n in ("load_prefix", "inputs_from", "snapshot",
                                                                  "read_tail", "compose_from", "inputs", "signature")]
    ps += [mock.patch.object(atlas_inputs, "from_database", trap), mock.patch.object(atlas_publisher, "Publisher", trap)]
    return trap, ps


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.pin, self.control = base / "view", base / "pin.json", base / "atlas_view.local.json"
        self.route = atlas_route.OfflineAtlas(self.control, clock=lambda: AT + timedelta(hours=1))
        self.trap, self.patches = forbid_old_producer()
        out = off.publish(M1, root=self.root, pins=pins_of(M1), evidence=off.evidence_quality(M1, None),
                          target=off.target_of(M1), current_target=lambda: off.target_of(M1), clock=lambda: AT)
        self.pid = out["publication_id"]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.trap.assert_not_called()
        self.tmp.cleanup()

    # helpers ----------------------------------------------------------------------------------------------
    def enable(self):
        self.assertEqual(atlas_view_control.main(["enable", "--view-root", str(self.root), "--pin", str(self.pin)],
                                                 control=self.control), 0)

    def write_pin(self, m=M1, pid=None, after=True, **over):
        pin = {"kind": atlas_route.PIN_KIND, **expected(m), "publication_id": pid or self.pid,
               "label": "Engineering fixture pin: retrospective; not an operational pin.", **over}
        self.pin.write_text(json.dumps(pin), encoding="utf-8")
        gate = self.route._state[1] or 0
        t = max(time.time_ns(), gate + 1) if after else gate - 10**9
        os.utime(self.pin, ns=(t, t))

    def gate(self, session=SESSION, generation=1, expose=lambda: None):
        self.route.daily_gate({"session": session, "daily_generation": generation}, expose)

    def get(self):
        code, body = atlas_route.reply(["atlas"], self.route)
        return code, (body if code == 200 else json.loads(body)["atlas"])

    def ready(self):
        self.enable()
        self.gate()
        self.write_pin()
        self.route.refresh()
        code, body = self.get()
        self.assertEqual(code, 200, body)
        return body

    def refused(self, state, why=None):
        code, st = self.get()
        self.assertEqual((code, st["state"]), (503, state), st)
        if why:
            self.assertIn(why, st["detail"])
        r = self.route.readiness()
        self.assertNotEqual(r["state"], "ready")
        self.assertIsNone(r["publication_id"])
        return st


class DefaultOff(Base):
    def test_absent_control_is_off_and_nothing_is_computed(self):
        self.gate()
        self.write_pin()
        self.route.refresh()
        self.refused("disabled", "switched off")
        code, body = atlas_route.reply(["atlas", "status"], self.route)
        self.assertEqual((code, json.loads(body)["atlas"]["state"]), (200, "disabled"))
        self.assertEqual(atlas_route.reply(["atlas", "nope"], self.route)[0], 404)

    def test_malformed_relative_or_false_controls_are_off(self):
        for content in ("{not json", json.dumps({"enabled": "true", "view_root": "/a", "pin": "/b"}),
                        json.dumps({"enabled": True, "view_root": "rel", "pin": "/b"}),
                        json.dumps({"enabled": False, "view_root": str(self.root), "pin": str(self.pin)}), "[]"):
            with self.subTest(content=content[:30]):
                self.control.write_text(content, encoding="utf-8")
                self.assertEqual(atlas_route.read_control(self.control), (False, None, None))

    def test_the_repository_ships_no_control_file(self):
        self.assertFalse((ROOT / "config" / "atlas_view.local.json").exists())
        self.assertIn("config/atlas_view.local.json", (ROOT / ".gitignore").read_text(encoding="utf-8"))


class ServedFromThePinnedView(Base):
    def test_ready_route_status_and_readiness_agree_with_the_bytes(self):
        body = self.ready()
        P = json.loads(body)
        self.assertEqual(body, (self.root / "views" / off.read_pointer(self.root)["view"] / "body.json").read_bytes())
        r = self.route.readiness()
        self.assertEqual((r["state"], r["publication_id"], r["bytes"]), ("ready", self.pid, len(body)))
        self.assertEqual((r["published_at"], r["model_version"], r["source_fingerprint"]),
                         (P["published_at"], P["model"]["version"], P["source"]["fingerprint"]))
        self.assertEqual(r["sha256"], off.sha256_bytes(body))
        self.assertIn("not an operational pin", r["label"])
        st = json.loads(atlas_route.reply(["atlas", "status"], self.route)[1])["atlas"]
        self.assertEqual((st["state"], st["daily"]["session"]), ("ready", SESSION))
        self.assertEqual(st["evidence"]["label"], "retrospective")

    def test_unchanged_ready_key_does_not_flicker(self):
        self.ready()
        first = self.route.readiness()
        for _ in range(3):
            self.route.refresh()
            self.get()
            self.assertEqual(self.route.readiness(), first)

    def test_readiness_and_status_are_memory_only(self):
        self.ready()
        boom = mock.Mock(side_effect=AssertionError("file read on /api/version or the status route"))
        with mock.patch.object(atlas_view, "_read", boom), mock.patch.object(atlas_view.Consumer, "_reply", boom), \
                mock.patch.object(atlas_route, "open", boom, create=True):
            self.assertEqual(self.route.readiness()["state"], "ready")
            self.assertEqual(json.loads(atlas_route.reply(["atlas", "status"], self.route)[1])["atlas"]["state"], "ready")
        boom.assert_not_called()

    def test_no_thread_is_started(self):
        n = threading.active_count()
        self.ready()
        self.route.refresh()
        self.route.readiness()
        self.assertEqual(threading.active_count(), n)


class DailyBinding(Base):
    def test_a_pin_older_than_the_daily_gate_is_never_promoted(self):
        self.enable()
        self.write_pin()                                   # written before the app's daily publication
        self.gate()
        os.utime(self.pin, ns=(self.route._state[1] - 10**9,) * 2)
        self.route.refresh()
        self.refused("stale", "never promoted")
        self.write_pin(after=True)                         # the verifier writes a new pin after the gate
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)

    def test_prior_view_withdrawn_before_a_changed_same_day_daily_is_exposed(self):
        self.ready()
        seen = []

        def expose():
            seen.append((self.get()[0], self.route.readiness()["state"]))
        self.gate(generation=2, expose=expose)              # same session, changed daily publication
        self.assertEqual(len(seen), 1)
        self.assertTrue(all(code == 503 and state != "ready" for code, state in seen), seen)
        self.route.refresh()                               # the same pin file is not re-admitted
        self.refused("stale", "never promoted")
        self.write_pin()
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)

    def test_a_newer_session_withdraws_the_view_and_needs_its_own_pin(self):
        self.ready()
        self.gate(session="2099-01-02", generation=2)
        self.route.refresh()
        self.refused("stale")
        self.write_pin()                                   # fresh file, but for the earlier session
        self.route.refresh()
        self.refused("stale", "A new pin is needed")

    def test_a_pin_for_a_future_session_is_refused(self):
        self.enable()
        self.gate(session="2001-01-01")
        self.write_pin()
        self.route.refresh()
        self.refused("stale", "later session")

    def test_waiting_before_any_daily_publication(self):
        self.enable()
        self.write_pin()
        self.route.refresh()
        self.refused("waiting", "daily publication")

    def test_a_gate_during_a_map_read_never_returns_the_old_view(self):
        self.ready()
        real, route = atlas_view.Consumer._reply, self.route

        def reply_then_gate(consumer):
            out = real(consumer)
            route.daily_gate({"session": SESSION, "daily_generation": 9}, lambda: None)
            return out
        with mock.patch.object(atlas_view.Consumer, "_reply", reply_then_gate):
            code, st = self.get()
        self.assertEqual((code, st["state"]), (503, "stale"))
        self.assertNotEqual(self.route.readiness()["state"], "ready")


class Refusals(Base):
    def test_missing_wrong_and_corrupt_pins(self):
        self.enable()
        self.gate()
        self.route.refresh()
        self.refused("waiting", "No engineering pin")
        cases = {"producer": ({"producer": "other/1"}, "failed", "another producer"),
                 "model": ({"model_version": "0" * 64}, "failed", "model version"),
                 "source": ({"source_fingerprint": M2.fingerprint}, "failed", "another source"),
                 "inputs": ({"inputs_digest": "f" * 64}, "failed", "pinned inputs"),
                 "evidence": ({"evidence": {"label": "other"}}, "failed", "evidence quality"),
                 "publication id too high": ({"publication_id": self.pid + 1}, "stale", "older than the expected"),
                 "sha256": ({"sha256": "a" * 64}, "failed", "not the expected one"),
                 "no label": ({"label": ""}, "failed", "lacks label"),
                 "wrong kind": ({"kind": "x"}, "failed", "not a MarketPulse"),
                 "boolean id": ({"publication_id": True}, "failed", "positive integer")}
        for what, (over, state, why) in cases.items():
            with self.subTest(what):
                self.write_pin(**over)
                self.route.refresh()
                self.refused(state, why)
        self.pin.write_text("{corrupt", encoding="utf-8")
        os.utime(self.pin, ns=(time.time_ns() + 3 * 10**9,) * 2)
        self.route.refresh()
        self.refused("failed", "could not be used")

    def test_a_pin_with_a_future_file_time_is_not_admitted(self):
        self.enable()
        self.gate()
        self.write_pin()
        t = time.time_ns() + 3600 * 10**9
        os.utime(self.pin, ns=(t, t))
        self.route.refresh()
        self.refused("failed", "in the future")

    def test_pin_removed_or_view_corrupted_after_admission_then_recovery(self):
        self.ready()
        self.pin.unlink()
        self.route.refresh()
        self.refused("waiting")
        self.write_pin()
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)
        view = self.root / "views" / off.read_pointer(self.root)["view"]
        (view / "body.json").write_bytes((view / "body.json").read_bytes()[:-5])
        self.refused("failed", "truncated")
        self.route.refresh()
        self.assertEqual(self.route.readiness()["state"], "failed")
        self.patches_stop_for_publish()
        out = off.publish(M1, root=self.root, pins=pins_of(M1), evidence=off.evidence_quality(M1, None),
                          target=off.target_of(M1), current_target=lambda: off.target_of(M1), clock=lambda: AT)
        self.patches_start()
        self.assertEqual(out["publication_id"], 2)
        self.refused("stale", "not the pinned")             # the pin still names publication 1
        self.write_pin(pid=2)
        self.route.refresh()
        self.assertEqual(self.route.readiness()["publication_id"], 2)

    def patches_stop_for_publish(self):
        for p in self.patches:
            p.stop()

    def patches_start(self):
        for p in self.patches:
            p.start()

    def test_superseded_publication_is_refused_even_with_its_pin(self):
        ptr1 = (self.root / "CURRENT").read_bytes()
        (self.root / "CURRENT").write_bytes(clone_view(self.root, off.read_pointer(self.root), 2))
        self.enable()
        self.gate()
        self.write_pin(pid=2)
        self.route.refresh()
        self.assertEqual(self.route.readiness()["publication_id"], 2)
        (self.root / "CURRENT").write_bytes(ptr1)
        self.write_pin(pid=1)
        self.route.refresh()
        self.refused("stale", "superseded by publication 2")

    def test_future_publication_time_is_refused(self):
        self.route.clock = lambda: AT - timedelta(hours=1)
        self.enable()
        self.gate()
        self.write_pin()
        self.route.refresh()
        self.refused("failed", "future")

    def test_a_control_pointing_elsewhere_is_not_served_from_the_old_admission(self):
        self.ready()
        other = Path(self.tmp.name) / "other-view"
        self.assertEqual(atlas_view_control.main(["enable", "--view-root", str(other), "--pin", str(self.pin)],
                                                 control=self.control), 0)
        self.refused("pending", "another view")
        self.route.refresh()
        self.refused("waiting", "No offline Atlas map")     # no view there: refused, never the old one


class ControlRollback(Base):
    def test_disable_rollback_and_recovery(self):
        body = self.ready()
        self.assertEqual(atlas_view_control.main(["disable"], control=self.control), 0)
        self.refused("disabled")                            # at once, without waiting for the engine
        self.assertEqual(atlas_view_control.main(["status"], control=self.control), 0)
        self.enable()
        self.assertEqual(self.get(), (200, body))           # same daily, same admitted pin
        self.control.unlink()                               # deleting the file is a rollback too
        self.refused("disabled")
        self.enable()
        self.assertEqual(self.get()[0], 200)

    def test_control_guards(self):
        self.assertEqual(atlas_view_control.main(["enable", "--view-root", "rel", "--pin", "/x"], control=self.control), 2)
        self.assertEqual(atlas_view_control.main(["enable", "--view-root", str(ROOT / "x"), "--pin", str(self.pin)],
                                                 control=self.control), 2)
        self.assertFalse(self.control.exists())


class Wiring(unittest.TestCase):
    """Static checks that hold without DuckDB: the shipped routes use atlas_route, the engine runs no producer."""

    def test_engine_has_no_in_process_producer_path(self):
        src = (ROOT / "src/market_pulse/intelligence/engine.py").read_text(encoding="utf-8")
        for gone in ("atlas_publisher", "prepare_atlas", "atlas_warmstart", "atlas.prepare", "atlas.STORE",
                     "atlas_step", "atlas_spawn"):
            self.assertNotIn(gone, src)
        self.assertIn("self.atlas.daily_gate(self.atlas_identity(", src)

    def test_routes_and_version_use_the_offline_route(self):
        server = (ROOT / "src/market_pulse/web/server.py").read_text(encoding="utf-8")
        self.assertIn('"atlas": atlas_route.ROUTE.readiness()', server)
        self.assertNotIn("atlas.STORE", server)
        api = (ROOT / "src/market_pulse/intelligence/api.py").read_text(encoding="utf-8")
        self.assertIn("return atlas_route.reply(parts, route)", api)
        self.assertNotIn("atlas.STORE", api)

    def test_retained_tabs_and_the_end_of_day_move_are_unchanged(self):
        core = (ROOT / "src/market_pulse/web/static/legacy/js/core.js").read_text(encoding="utf-8")
        self.assertIn("export const ATLAS_ENABLED = true;", core)
        self.assertIn("export const TABS = ['pulse', 'rotation', ...(ATLAS_ENABLED ? ['atlas'] : []), 'sectors', "
                      "'stocks', 'stock', 'setup'];", core)
        self.assertIn("t === 'data' || t === 'eod' ? 'setup'", core)          # End of day folded into Setup
        app = (ROOT / "src/market_pulse/web/static/legacy/js/app.js").read_text(encoding="utf-8")
        for tab in ("renderPulse", "renderSectors", "renderStocks", "renderStockPage", "renderSetup", "renderRotation",
                    "renderAtlas"):
            self.assertIn(tab, app)

    def test_only_the_route_imports_the_consumer_and_nothing_imports_the_producer(self):
        for p in (ROOT / "src").rglob("*.py"):
            if p.name in ("atlas_offline.py", "atlas_view.py", "atlas_route.py"):
                continue
            text = p.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^\s*(from|import)\s.*\b(atlas_offline|atlas_view)\b", str(p))


class NativeQaScript(unittest.TestCase):
    """scripts/atlas_route_check.py, the native QA invocation, on the synthetic panel (no private data)."""

    def test_synthetic_run_passes_every_step_and_writes_nothing_in_the_repository(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/atlas_route_check.py"), "--work", d,
                                  "--synthetic"], cwd=ROOT, capture_output=True, text=True, timeout=600)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertNotIn("FAIL", out.stdout)
            self.assertIn("RESULT: all steps passed", out.stdout)
        self.assertFalse((ROOT / "config" / "atlas_view.local.json").exists())

    def test_guards(self):
        from atlas_route_check import main
        self.assertEqual(main(["--work", str(ROOT / "x"), "--synthetic"]), 2)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(main(["--work", d, "--", "--db", "x"]), 2)
            self.assertEqual(main(["--work", d, "--", "--out", d, "--publication-id", "1", "--pin-out", d]), 2)


@unittest.skipUnless(HAVE_DB, "needs the app's DuckDB package")
class EngineAndApi(unittest.TestCase):
    """The real engine on the synthetic NSE fixture and the real api.handle route, with the old producer forbidden."""

    def test_engine_gate_withdraws_before_the_daily_put_and_computes_no_map(self):
        from datetime import date
        import rotation_fixture as fixture
        from market_pulse.intelligence import api, engine
        trap, patches = forbid_old_producer()
        with tempfile.TemporaryDirectory() as d:
            route = atlas_route.OfflineAtlas(Path(d) / "control.json")
            published = api.Published()
            for p in patches:
                p.start()
            try:
                eng = engine.Engine(fixture.database(), published=published,
                                    clock=lambda: fixture.at(date(2026, 12, 7), 8, 0),
                                    row_reader=fixture.intraday_reader(), atlas_route=route)
                seen, real_put = [], published.put

                def put(bundle):
                    seen.append(route._state[0])
                    real_put(bundle)
                published.put = put
                done = eng.step()
                eng.atlas_refresh()
                self.assertTrue(done["daily"].startswith("published"), done)
                self.assertTrue(seen and seen[0]["session"] == fixture.END.isoformat(), seen)
                code, body = api.handle("/api/rotation/atlas", {}, date(2026, 12, 7), published)
                self.assertEqual((code, json.loads(body)["atlas"]["state"]), (503, "disabled"))
                code, body = api.handle("/api/rotation/atlas/status", {}, date(2026, 12, 7), published)
                self.assertEqual(code, 200)
                eng.daily_key = None                               # a changed same-day daily
                eng.step()
                self.assertEqual(route._state[0]["daily_generation"], published.generation)
                eng.stop()
            finally:
                for p in patches:
                    p.stop()
        trap.assert_not_called()


if __name__ == "__main__":
    unittest.main()
