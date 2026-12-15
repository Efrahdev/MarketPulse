"""Stocks ranked readiness (15 Dec 2026): what the Atlas map route answers, and why, across publication, a restart,
stale or mismatched data and recovery; and the build's wait behind bulk background work.

In the 14 Dec isolated preview /api/rotation/atlas answered 503 while Rotation's prepared workspace answered 200.
atlas.Store gives a 503 for exactly four reasons, each with its own body: the switch is off; no map is published yet
(still queued, reading or building, or failed); the published map is not for the current daily data. These tests pin
that every refusal names its reason and, while a build runs, its phase; that a restart never serves anything before
its own build for the current target lands; that an older map is never served as current; and that the build is no
longer held back for long by bulk catch-up work. Deterministic: builds run on the test's own thread (ManualSpawn).
Run: python -m unittest tests/test_rs_readiness.py
"""
from __future__ import annotations

import json
import threading
import time
import unittest
from unittest import mock

import test_atlas_publisher as tap
from test_atlas import target
from market_pulse import admission
from market_pulse.admission import Admission
from market_pulse.intelligence import atlas, atlas_publisher as ap


def body_of(store):
    """GET /api/rotation/atlas through the route itself (api.atlas_reply): status and decoded JSON body."""
    from market_pulse.intelligence import api
    code, body = api.atlas_reply(["atlas"], store=store)
    return code, json.loads(body)


class Lifecycle(tap.Base):
    def restart(self):
        """A new process: a new store (nothing published) and a new publisher, on the same switch file."""
        self.store = atlas.Store(self.switch.path)
        self.spawn = tap.ManualSpawn()
        self.pub = ap.Publisher(self.store, clock=self.clock.now, monotonic=lambda: self.clock.mono,
                                spawn=self.spawn, wake=self.wake)

    def test_publish_then_serve_only_the_matching_map(self):
        t1 = target("2026-12-11", 1)
        code, b = body_of(self.store)
        self.assertEqual((code, b["error"]), (503, "No Atlas map is published yet."))
        self.pub.due(t1)
        r = self.store.readiness()
        self.assertEqual((r["state"], r["progress"]["phase"], r["progress"]["target_session"]), ("pending", "queued", "2026-12-11"))
        self.assertEqual(self.step(), "started")
        code, b = body_of(self.store)
        self.assertEqual(code, 503)
        self.assertEqual(b["atlas"]["progress"]["phase"], "building")             # the 503 says where the build stands
        self.assertEqual(self.store.readiness()["progress"]["phase"], "building")  # and so does the version tick
        self.spawn.run()
        code, P = body_of(self.store)
        self.assertEqual(code, 200)
        self.assertEqual(P["freezes"][-1]["session"], "2026-12-11")
        r = self.store.readiness()
        self.assertEqual(r["state"], "ready")
        self.assertIsNone(r["progress"])                                           # a ready map carries no phase
        self.assertEqual(r["published_at"], P["published_at"])

    def test_restart_serves_nothing_until_its_own_build_for_the_current_target_lands(self):
        t1 = target("2026-12-11", 1)
        self.pub.due(t1); self.step(); self.spawn.run()
        before = self.store.serve()[1]
        self.clock.advance(120)
        self.restart()
        code, b = body_of(self.store)
        self.assertEqual((code, b["error"], b["atlas"]["last_good"]), (503, "No Atlas map is published yet.", None))
        t1b = target("2026-12-11", 1)                                               # the new process's first daily put
        self.pub.due(t1b); self.step()
        code, b = body_of(self.store)
        self.assertEqual((code, b["atlas"]["state"], b["atlas"]["progress"]["phase"]), (503, "pending", "building"))
        self.spawn.run()
        code, P = body_of(self.store)
        self.assertEqual(code, 200)
        self.assertNotEqual(self.store.serve()[1], before)                          # its own publication time
        self.assertEqual(P["freezes"][-1]["session"], "2026-12-11")

    def test_new_daily_data_refuses_the_old_map_at_once_and_recovers_with_its_own(self):
        t1, t2 = target("2026-12-11", 1), target("2026-12-12", 2)
        self.pub.due(t1); self.step(); self.spawn.run()
        self.pub.due(t2)                                                             # the daily gate, before Rotation shows new data
        code, b = body_of(self.store)
        self.assertEqual((code, b["error"]), (503, "The Atlas map is not current."))
        self.assertEqual(b["atlas"]["last_good"]["last_session"], "2026-12-11")      # dated, never served as current
        r = self.store.readiness()
        self.assertEqual((r["state"], r["progress"]["target_session"]), ("pending", "2026-12-12"))
        self.step(); self.spawn.run()
        code, P = body_of(self.store)
        self.assertEqual((code, P["freezes"][-1]["session"]), (200, "2026-12-12"))

    def test_a_map_for_another_session_fails_with_its_reason_then_recovers(self):
        self.inputs["2026-12-12"] = tap.M2                                           # inputs end on 11 Dec
        t = target("2026-12-12", 1)
        self.pub.due(t); self.step(); self.spawn.run()
        code, b = body_of(self.store)
        self.assertEqual(code, 503)
        self.assertEqual(b["atlas"]["state"], "failed")
        self.assertIn("the built map is for 2026-12-11, not the target session 2026-12-12", b["atlas"]["detail"])
        r = self.store.readiness()
        self.assertEqual((r["state"], r["progress"]["phase"]), ("failed", "failed"))
        self.assertIn("next try in 60 s", r["retry"])
        self.inputs["2026-12-12"] = tap.M3                                           # the inputs now end on the target
        self.assertEqual(self.step(), "waiting")                                     # the bounded backoff holds
        self.clock.advance(61)
        self.assertEqual(self.step(), "started"); self.spawn.run()
        self.assertEqual(body_of(self.store)[0], 200)

    def test_a_missing_warm_start_file_is_named_in_the_refusal(self):
        from market_pulse.intelligence import atlas_warmstart

        def missing(tgt):
            raise atlas_warmstart.Unavailable("Warm-start manifest not found (warmstart_manifest.json)")
        self.pub.due(target("2026-12-11", 1))
        self.assertEqual(self.pub.step(missing, self.clock.mono), "failed")
        code, b = body_of(self.store)
        self.assertEqual((code, b["error"], b["atlas"]["state"]), (503, "No Atlas map is published yet.", "failed"))
        self.assertIn("Warm-start manifest not found", b["atlas"]["detail"])
        self.assertIn("Warm-start manifest not found", self.store.readiness()["detail"])

    def test_switched_off_is_its_own_reason(self):
        self.pub.due(target("2026-12-11", 1)); self.step(); self.spawn.run()
        self.switch.write('{"producer_enabled": false}')
        code, b = body_of(self.store)
        self.assertEqual((code, b["error"], b["atlas"]["state"]), (503, "The Atlas map is switched off.", "disabled"))

    def test_readiness_stays_small(self):
        self.pub.due(target("2026-12-11", 1)); self.step()
        self.assertLess(len(json.dumps(self.store.readiness())), 600)


class BulkWait(unittest.TestCase):
    """The build gives way to bulk catch-up work only for a bounded total; a user's request still holds it."""

    def hold(self, adm, kind, release):
        def run():
            ctx = adm.working(kind) if kind in ("ingest", "foreground") else adm.background(kind)
            with ctx:
                release.wait(10)
        th = threading.Thread(target=run)
        th.start()
        while not adm.state()["active"][kind]:
            time.sleep(0.001)
        return th

    def build(self, adm, pauses):
        waits = []

        def run():
            with adm.background("atlas"):
                for _ in range(pauses):
                    waits.append(adm.pause())
        th = threading.Thread(target=run)
        th.start()
        th.join(30)
        return waits

    def test_behind_continuous_history_the_total_wait_is_capped(self):
        adm, release = Admission(), threading.Event()
        with mock.patch.dict(admission.BUDGET, {"atlas": (0.05, float("inf"))}), \
                mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.2):
            th = self.hold(adm, "history", release)
            try:
                waits = self.build(adm, 20)                     # 20 pause points: 1.0 s before the cap
            finally:
                release.set(); th.join(5)
        self.assertLess(sum(waits), 0.45)
        self.assertEqual(waits[-1], 0.0)                        # past the cap history no longer holds it

    def test_a_users_request_still_holds_the_build_after_the_cap(self):
        adm = Admission()
        with mock.patch.dict(admission.BUDGET, {"atlas": (0.05, float("inf"))}), \
                mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.0):
            release = threading.Event()
            th = self.hold(adm, "foreground", release)
            try:
                waits = self.build(adm, 3)
            finally:
                release.set(); th.join(5)
        self.assertTrue(all(w >= 0.04 for w in waits), waits)

    def test_other_kinds_are_unchanged(self):
        adm, release = Admission(), threading.Event()
        with mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.0), mock.patch.dict(admission.BUDGET, {"warm": (0.05, 60.0)}):
            th = self.hold(adm, "history", release)
            try:
                with adm.background("warm"):
                    w = adm.pause()                             # warm still waits behind history, as before
            finally:
                release.set(); th.join(5)
        self.assertGreater(w, 0.0)

    # Mixed workloads (independent review, 15 Dec 2026): the bulk budget is charged only for the stretches when
    # nothing but history or warm is active, re-read as work starts and stops during one pause.
    def later(self, delay, fn):
        th = threading.Timer(delay, fn)
        th.start()
        return th

    def one_pause(self, adm):
        out = {}

        def run():
            with adm.background("atlas"):
                t0 = time.monotonic()
                out["waited"] = adm.pause()
                out["at"] = time.monotonic() - t0
                out["bulk"] = adm.local.bulk
        th = threading.Thread(target=run)
        th.start()
        return th, out

    def test_urgent_then_bulk_charges_only_the_bulk_stretch(self):
        # a user's request and history together; the request ends at 0.15 s, history goes on: 0.15 s uncharged,
        # then 0.2 s of bulk budget. The first cut decided once at the start and waited out the 10 s pause.
        adm = Admission()
        with mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.2):
            stop_h, stop_f = threading.Event(), threading.Event()
            h, f = self.hold(adm, "history", stop_h), self.hold(adm, "foreground", stop_f)
            try:
                t = self.later(0.15, stop_f.set)
                th, out = self.one_pause(adm)
                th.join(5); t.join()
            finally:
                stop_h.set(); stop_f.set(); h.join(5); f.join(5)
        self.assertGreater(out["waited"], 0.3)
        self.assertLess(out["waited"], 0.6)
        self.assertAlmostEqual(out["bulk"], 0.2, delta=0.03)

    def test_bulk_then_urgent_is_not_charged_and_still_holds_the_build(self):
        # history alone for 0.05 s, then a request joins until 0.30 s: the build waits for the request (the first cut
        # stopped at the 0.2 s bulk cap while the request was still running) and charges only the history-only time
        adm = Admission()
        with mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.2):
            stop_h, stop_f, ended = threading.Event(), threading.Event(), {}
            h = self.hold(adm, "history", stop_h)

            def request():
                with adm.working("foreground"):
                    stop_f.wait(10)
                ended["at"] = time.monotonic()
            try:
                started = time.monotonic()
                th, out = self.one_pause(adm)
                time.sleep(0.05)
                r = threading.Thread(target=request); r.start()
                t = self.later(0.25, stop_f.set)
                th.join(5); r.join(5); t.join()
            finally:
                stop_h.set(); stop_f.set(); h.join(5)
        self.assertGreaterEqual(started + out["at"], ended["at"] - 0.01)   # returned only after the request ended
        self.assertAlmostEqual(out["bulk"], 0.2, delta=0.04)               # 0.05 before + 0.15 after the request
        self.assertLess(out["waited"], 0.7)

    def test_collector_and_prebuild_are_never_charged(self):
        for kind in ("ingest", "snapshot"):
            adm = Admission()
            with mock.patch.dict(admission.BUDGET, {"atlas": (0.15, float("inf"))}), \
                    mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.05):
                stop_h, stop_k = threading.Event(), threading.Event()
                h, k = self.hold(adm, "history", stop_h), self.hold(adm, kind, stop_k)
                try:
                    th, out = self.one_pause(adm)
                    th.join(5)
                finally:
                    stop_h.set(); stop_k.set(); h.join(5); k.join(5)
            self.assertGreaterEqual(out["waited"], 0.14, kind)   # held the whole pause, past the bulk budget
            self.assertEqual(out["bulk"], 0.0, kind)

    def test_one_pause_still_waits_at_most_its_single_limit(self):
        # the per-pause limit is unchanged: a long request holds each pause point for at most that long
        adm, release = Admission(), threading.Event()
        with mock.patch.dict(admission.BUDGET, {"atlas": (0.1, float("inf"))}):
            f = self.hold(adm, "foreground", release)
            try:
                th, out = self.one_pause(adm)
                th.join(5)
            finally:
                release.set(); f.join(5)
        self.assertAlmostEqual(out["waited"], 0.1, delta=0.05)

    def test_budget_is_kept_across_pauses_and_spent_once(self):
        adm, release = Admission(), threading.Event()
        with mock.patch.dict(admission.BUDGET, {"atlas": (0.08, float("inf"))}), \
                mock.patch.object(admission, "ATLAS_BULK_WAIT", 0.2):
            h = self.hold(adm, "history", release)
            try:
                waits = self.build(adm, 6)
            finally:
                release.set(); h.join(5)
        self.assertAlmostEqual(sum(waits), 0.2, delta=0.05)
        self.assertEqual(waits[-1], 0.0)


if __name__ == "__main__":
    unittest.main()
