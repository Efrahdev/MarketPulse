"""Forward Atlas routes served from the validated offline view (atlas_route), behind the default-off control.

Synthetic inputs only. Covers: default off; the trusted daily pin (independent of the view's metadata) bound to the
exact daily source and the gate receipt, so a copied, rewritten or rebuilt old pin never clears a newer gate; the prior
view withdrawn before a newer or changed same-day daily is exposed; a changed or removed pin, a disable or a repoint
refusing at once, also for a GET already past its check;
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
DAILY_FP, DAILY_MODEL = "d" * 24, "rotation-model-1"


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
    tick = 0

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.pin, self.control = base / "view", base / "pin.json", base / "atlas_view.local.json"
        self.route = atlas_route.OfflineAtlas(self.control, clock=lambda: AT + timedelta(hours=1))
        self.trap, self.patches = forbid_old_producer()
        out = off.publish(M1, root=self.root, pins=pins_of(M1), evidence=off.evidence_quality(M1, None),
                          target=off.target_of(M1), current_target=lambda: off.target_of(M1), clock=lambda: AT)
        self.pid, self.sha = out["publication_id"], out["sha256"]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.trap.assert_not_called()
        self.tmp.cleanup()

    # helpers ----------------------------------------------------------------------------------------------
    def enable(self, root=None):
        self.assertEqual(atlas_view_control.main(["enable", "--view-root", str(root or self.root), "--pin",
                                                  str(self.pin)], control=self.control), 0)

    def pin_body(self, m=M1, pid=None, daily=None, **over):
        cur = self.route._state[0] or {}
        d = {"session": SESSION, "daily_generation": cur.get("daily_generation", 1),
             "receipt": cur.get("receipt", "0" * 32), "source_fingerprint": cur.get("source_fingerprint", DAILY_FP),
             "model_version": cur.get("model_version", DAILY_MODEL), **(daily or {})}
        return {"kind": atlas_route.PIN_KIND, **expected(m), "publication_id": pid or self.pid, "sha256": self.sha,
                "daily": d, "label": "Engineering fixture pin: retrospective; not an operational pin.", **over}

    def put_pin(self, raw: bytes):
        """Write the pin and give it a unique file time, so a change is never hidden by timestamp granularity.
        (The time decides nothing: admission is by the pin's content against the gate.)"""
        self.pin.write_bytes(raw)
        Base.tick += 1
        t = 10**18 + Base.tick * 10**6
        os.utime(self.pin, ns=(t, t))

    def write_pin(self, m=M1, pid=None, daily=None, **over):
        self.put_pin(json.dumps(self.pin_body(m, pid, daily, **over)).encode())

    def gate(self, session=SESSION, generation=1, fp=DAILY_FP, model=DAILY_MODEL, expose=lambda: None):
        self.route.daily_gate({"session": session, "daily_generation": generation, "source_fingerprint": fp,
                               "model_version": model}, expose)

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
    def test_a_pin_for_no_current_gate_is_refused(self):
        self.enable()
        self.write_pin()                                   # names receipt 000..., which no gate has drawn
        self.gate()
        self.route.refresh()
        self.refused("stale", "never reused")
        self.write_pin()                                   # the verifier writes a pin for this gate's receipt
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
        self.route.refresh()
        self.refused("stale", "never reused")
        self.write_pin()
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)

    def test_a_newer_session_withdraws_the_view_and_needs_its_own_pin(self):
        self.ready()
        self.gate(session="2099-01-02", generation=2)
        self.route.refresh()
        self.refused("stale")
        self.write_pin(daily={"session": SESSION})          # current receipt, but the earlier session
        self.route.refresh()
        self.refused("stale", "A new pin is needed")

    def test_a_pin_for_a_later_session_is_refused(self):
        self.enable()
        self.gate(session="2001-01-01")
        self.write_pin(daily={"session": SESSION})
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
            route.daily_gate({"session": SESSION, "daily_generation": 9, "source_fingerprint": DAILY_FP,
                              "model_version": DAILY_MODEL}, lambda: None)
            return out
        with mock.patch.object(atlas_view.Consumer, "_reply", reply_then_gate):
            code, st = self.get()
        self.assertEqual((code, st["state"]), (503, "stale"))
        self.assertNotEqual(self.route.readiness()["state"], "ready")


class ReplayAndSource(Base):
    """QA finding A: a pin binds the exact daily source and one gate; no copy, rewrite or rebuild clears a newer gate."""

    def test_identical_old_pin_rewritten_after_a_new_gate_stays_refused(self):
        self.ready()
        old = self.pin.read_bytes()
        self.gate(generation=2)                             # the same day's daily data, corrected
        self.route.refresh()
        self.refused("stale", "never reused")
        self.put_pin(old)                                   # identical bytes, written after the gate
        self.route.refresh()
        self.refused("stale", "never reused")
        self.assertIsNone(self.route.readiness()["publication_id"])

    def test_an_old_pin_with_a_new_receipt_but_the_old_source_is_refused(self):
        self.ready()
        self.gate(generation=2, fp="e" * 24)                # corrected daily data: another source fingerprint
        self.write_pin(daily={"source_fingerprint": DAILY_FP})   # current receipt, older or rebuilt source
        self.route.refresh()
        self.refused("stale", "other daily data")
        self.write_pin(daily={"model_version": "rotation-model-0", "source_fingerprint": "e" * 24})
        self.route.refresh()
        self.refused("stale", "other daily data")
        self.write_pin(daily={"daily_generation": 1})       # the right source, the earlier generation
        self.route.refresh()
        self.refused("stale", "never reused")
        self.write_pin()                                    # recomputed for this gate and source
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)

    def test_receipts_are_fresh_per_gate_even_for_identical_identities(self):
        self.gate()
        r1 = self.route._state[0]["receipt"]
        self.gate()
        r2 = self.route._state[0]["receipt"]
        self.assertNotEqual(r1, r2)
        self.assertRegex(r1, r"^[0-9a-f]{32}$")

    def test_the_status_shows_the_gate_values_an_operator_needs(self):
        self.enable()
        self.gate(generation=4)
        self.route.refresh()
        st = json.loads(atlas_route.reply(["atlas", "status"], self.route)[1])["atlas"]
        self.assertEqual(st["daily"], {"session": SESSION, "daily_generation": 4,
                                       "receipt": self.route._state[0]["receipt"]})
        self.assertNotIn("source_fingerprint", st["daily"])   # truth is recomputed by the verifier, never copied

    def test_no_file_time_admits_or_refuses(self):
        self.enable()
        self.gate()
        self.write_pin()
        for t in (1, 2 * 10**18):                           # far past, far future: content decides
            os.utime(self.pin, ns=(t, t))
            self.route.refresh()
            self.assertEqual(self.get()[0], 200)

    def test_sha256_and_daily_part_are_required(self):
        body = self.pin_body()
        for what, change in {"no sha256": lambda b: b.pop("sha256"), "short sha256": lambda b: b.update(sha256="ab"),
                             "no daily": lambda b: b.pop("daily"),
                             "no receipt": lambda b: b["daily"].pop("receipt"),
                             "no source": lambda b: b["daily"].pop("source_fingerprint"),
                             "bool generation": lambda b: b["daily"].update(daily_generation=True),
                             "daily session not the map's": lambda b: b["daily"].update(session="2001-01-01")}.items():
            with self.subTest(what):
                b = json.loads(json.dumps(body))
                change(b)
                with self.assertRaises(ValueError):
                    atlas_route.check_pin(b)


class PromptWithdrawal(Base):
    """QA finding B: a pin changed or removed after admission refuses at once, before any refresh, readiness too."""

    def test_pin_changed_to_another_publication_without_refresh(self):
        self.ready()
        self.write_pin(pid=self.pid + 1)
        self.refused("pending", "changed or was removed")
        st = json.loads(atlas_route.reply(["atlas", "status"], self.route)[1])["atlas"]
        self.assertEqual(st["state"], "pending")
        self.route.refresh()
        self.refused("stale", "older than the expected")

    def test_pin_removed_without_refresh_then_restored(self):
        body = self.ready()
        self.pin.unlink()
        self.refused("pending", "changed or was removed")
        self.route.refresh()
        self.refused("waiting", "No engineering pin")
        self.write_pin()
        self.assertEqual(self.get()[0], 503)                # a new pin is not served before the engine checks it
        self.route.refresh()
        self.assertEqual(self.get(), (200, body))

    def test_hot_path_reads_no_pin_or_body_and_holds_no_lock_over_io(self):
        self.ready()
        boom = mock.Mock(side_effect=AssertionError("pin or body read on readiness"))
        with mock.patch.object(atlas_view, "_read", boom), mock.patch.object(atlas_view.Consumer, "_reply", boom), \
                mock.patch.object(atlas_route, "open", boom, create=True):
            self.assertEqual(self.route.readiness()["state"], "ready")
        stat = atlas_route._stat

        def stat_outside_lock(path):
            self.assertFalse(self.route._lock.locked(), "stat under the route lock")
            return stat(path)
        with mock.patch.object(atlas_route, "_stat", stat_outside_lock):
            self.route.readiness()
            self.get()
            self.route.refresh()


class HeldReads(Base):
    """QA finding C: a GET already past its check is refused when a disable, repoint, pin change or gate overtook it."""

    def held(self, act):
        real, route = self.route._check, self.route
        seen = {}

        def check_then_act(adm, highest):
            out = real(adm, highest)
            act()
            seen["readiness"] = route.readiness()["state"]
            return out
        with mock.patch.object(route, "_check", check_then_act):
            code, st = self.get()
        return code, st, seen["readiness"]

    def test_disable_while_held_then_recovery(self):
        body = self.ready()
        code, st, during = self.held(lambda: atlas_view_control.main(["disable"], control=self.control))
        self.assertEqual((code, st["state"], during), (503, "disabled", "disabled"))
        self.refused("disabled")                            # the next GET too
        self.enable()
        self.assertEqual(self.get(), (200, body))           # recovery: same gate, same admitted pin

    def test_control_deleted_while_held(self):
        self.ready()
        code, st, during = self.held(self.control.unlink)
        self.assertEqual((code, st["state"], during), (503, "disabled", "disabled"))

    def test_repoint_while_held(self):
        self.ready()
        other = Path(self.tmp.name) / "other-view"
        code, st, during = self.held(lambda: self.enable(root=other))
        self.assertEqual((code, st["state"]), (503, "pending"))
        self.assertNotEqual(during, "ready")
        self.route.refresh()
        self.refused("waiting", "No offline Atlas map")
        self.enable()
        self.route.refresh()
        self.assertEqual(self.get()[0], 200)

    def test_pin_changed_or_removed_while_held(self):
        self.ready()
        code, st, during = self.held(lambda: self.write_pin(pid=self.pid + 1))
        self.assertEqual((code, st["state"], during), (503, "pending", "pending"))
        self.write_pin()
        self.route.refresh()
        code, st, during = self.held(self.pin.unlink)
        self.assertEqual((code, st["state"], during), (503, "pending", "pending"))

    def test_gate_while_held_commits_nothing(self):
        self.ready()
        before = self.route._state
        code, st, during = self.held(lambda: self.gate(generation=2))
        self.assertEqual((code, st["state"]), (503, "stale"))
        self.assertNotEqual(during, "ready")
        self.assertIsNone(self.route._state[3])              # the held result was not committed
        self.assertIsNot(self.route._state, before)

    def test_disable_between_commit_and_return(self):
        self.ready()
        real, route = self.route._check_and_commit, self.route

        def commit_then_disable(adm):
            out = real(adm)
            atlas_view_control.main(["disable"], control=self.control)
            return out
        with mock.patch.object(route, "_check_and_commit", commit_then_disable):
            code, st = self.get()
        self.assertEqual((code, st["state"]), (503, "disabled"))

    def test_concurrent_held_get_with_a_real_thread(self):
        body = self.ready()
        real, route = self.route._check, self.route
        checked, release, out = threading.Event(), threading.Event(), {}

        def paused(adm, highest):
            r = real(adm, highest)
            checked.set()
            release.wait(10)
            return r
        with mock.patch.object(route, "_check", paused):
            t = threading.Thread(target=lambda: out.setdefault("r", self.get()))
            t.start()
            self.assertTrue(checked.wait(10))
            atlas_view_control.main(["disable"], control=self.control)
            self.assertEqual(route.readiness()["state"], "disabled")
            release.set()
            t.join(10)
        self.assertEqual(out["r"][0], 503)
        self.refused("disabled")
        self.enable()
        self.assertEqual(self.get(), (200, body))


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
        self.put_pin(b"{corrupt")
        self.route.refresh()
        self.refused("failed", "could not be used")

    def test_view_corrupted_after_admission_then_recovery(self):
        self.ready()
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
        self.refused("failed", "not the expected one")      # the pin still names publication 1 and its digest
        self.sha = out["sha256"]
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
        ptr2 = clone_view(self.root, off.read_pointer(self.root), 2)
        (self.root / "CURRENT").write_bytes(ptr2)
        self.enable()
        self.gate()
        sha1, self.sha = self.sha, json.loads(ptr2)["sha256"]
        self.write_pin(pid=2)
        self.route.refresh()
        self.assertEqual(self.route.readiness()["publication_id"], 2)
        (self.root / "CURRENT").write_bytes(ptr1)
        self.sha = sha1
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
        self.enable(root=other)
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
                self.assertEqual(seen[0]["daily_generation"], published.generation)
                self.assertRegex(seen[0]["source_fingerprint"], r"^[0-9a-f]{24}$")
                self.assertEqual(seen[0]["model_version"], eng.daily_result.model_version)
                self.assertRegex(seen[0]["receipt"], r"^[0-9a-f]{32}$")
                code, body = api.handle("/api/rotation/atlas", {}, date(2026, 12, 7), published)
                self.assertEqual((code, json.loads(body)["atlas"]["state"]), (503, "disabled"))
                code, body = api.handle("/api/rotation/atlas/status", {}, date(2026, 12, 7), published)
                self.assertEqual(code, 200)
                first = route._state[0]
                eng.daily_key = None                               # a changed same-day daily
                eng.step()
                self.assertEqual(route._state[0]["daily_generation"], published.generation)
                self.assertNotEqual(route._state[0]["receipt"], first["receipt"])
                eng.stop()
            finally:
                for p in patches:
                    p.stop()
        trap.assert_not_called()


if __name__ == "__main__":
    unittest.main()
