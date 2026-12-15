"""Rotation rebuild (7 Dec 2026): candidate buckets, funnel, caps, live-list transitions, the workspace API
(date picker, clocks), the Rotation Impulse and the /rotation redirect. Synthetic data only (rotation_fixture)."""
from copy import deepcopy
from datetime import date, timedelta
import json
from unittest import TestCase

import duckdb
import numpy as np

import rotation_fixture as fixture
from market_pulse.intelligence import api, board, compute, impulse, schema, selection, transitions
from market_pulse.web.server import rotation_location

TODAY = date(2026, 12, 7)


class Selection(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = fixture.database()
        cls.result = compute.run(compute.load_inputs(cls.db, fixture.END))
        cls.t = cls.result.inputs.panel.T - 1
        cls.cfg = selection.config()

    def evaluate(self, cfg=None, t=None):
        return selection.evaluate(self.result, self.t if t is None else t, cfg or self.cfg)

    def test_one_bucket_each_with_precedence(self):
        for t in range(self.t - 10, self.t + 1):
            out = self.evaluate(t=t)
            for r in out["rows"]:
                self.assertIn(r["bucket"], (None, *selection.BUCKETS))
                codes = set(r["reasons"])
                if any(c.startswith("fading_") for c in codes):
                    self.assertEqual(r["bucket"], "fading", r)
                elif any(c.startswith("extended_") for c in codes):
                    self.assertEqual(r["bucket"], "extended", r)
                if r["bucket"] == "leadership":
                    self.assertTrue({"stock_leading", "group_leading", "data_coverage", "entry_quality_and_risk",
                                     "setup", "eligible"} <= codes, r)
                if r["bucket"] in ("emerging", "early_observation"):
                    self.assertTrue({"stock_emerging", "group_emerging", "data_coverage"} <= codes, r)
                if r["bucket"] == "early_observation":
                    self.assertIn("not_setup", codes)
            self.assertEqual(sum(out["counts"].values()), sum(1 for r in out["rows"] if r["bucket"]))

    def test_funnel_reconciles_and_never_grows(self):
        for t in range(self.t - 10, self.t + 1):
            out = self.evaluate(t=t)
            counts = [f["count"] for f in out["funnel"]]
            self.assertEqual([f["stage"] for f in out["funnel"]], list(selection.FUNNEL))
            self.assertEqual(counts, sorted(counts, reverse=True), out["funnel"])
            primary = sum(1 for r in out["rows"] if r["bucket"] in ("emerging", "leadership"))
            self.assertEqual(out["funnel"][-3]["count"], primary)
            self.assertEqual(out["funnel"][-1]["count"], len(out["shortlist"]))
            self.assertLessEqual(len(out["shortlist"]), self.cfg["selection"]["shortlist"]["max_total"])

    def test_thresholds_come_from_the_config(self):
        cfg = deepcopy(self.cfg)
        cfg["selection"]["emerging"]["min_momentum"] = 101
        cfg["selection"]["leadership"]["min_momentum"] = 101
        out = self.evaluate(cfg)
        self.assertEqual(out["counts"]["emerging"] + out["counts"]["leadership"] + out["counts"]["early_observation"], 0)
        self.assertEqual(out["shortlist"], [])
        loose = deepcopy(self.cfg)
        loose["selection"]["common"].update(min_data_coverage=0, min_entry_quality=0, max_risk=101, min_participation=0)
        self.assertGreaterEqual(self.evaluate(loose)["funnel"][8]["count"], self.evaluate()["funnel"][8]["count"])

    def test_unknown_risk_fails_the_entry_gate(self):
        risk = self.result.stock["risk"]
        saved = risk[self.t].copy()
        try:
            risk[self.t] = np.nan
            out = self.evaluate()
            self.assertTrue(all("not_entry_quality_and_risk" in r["reasons"] for r in out["rows"]))
            self.assertEqual(out["shortlist"], [])
        finally:
            risk[self.t] = saved

    def test_selection_never_changes_a_score(self):
        before = {k: v.copy() for k, v in self.result.stock.items() if isinstance(v, np.ndarray)}
        self.evaluate()
        for k, v in before.items():
            self.assertTrue(np.array_equal(v, self.result.stock[k], equal_nan=True), k)

    def test_primary_group_falls_back_only_when_the_industry_is_small(self):
        groups = selection.primary_groups(self.result, self.t)
        ind = self.result.evidence["industry"]
        for level, g, other, reason in groups:
            if level == "industry":
                self.assertGreaterEqual(ind.values["eligible_members"][self.t, g], 4)
                self.assertIsNone(reason)
            else:
                self.assertLess(ind.values["eligible_members"][self.t, other], 4)
                self.assertIn("sector used", reason)


def row(sym, bucket, sector, industry, **kw):
    base = {"symbol": sym, "bucket": bucket, "sector": sector, "industry": industry, "group_emergence": 80,
            "acceleration_pct": 1.0, "entry_quality": 70, "momentum": 70, "peer_rs20_pct": 1.0, "group_momentum": 60}
    base.update(kw)
    return base


class Shortlist(TestCase):
    caps = {"max_total": 7, "max_per_sector": 3, "max_per_industry": 2, "start_with": "emerging"}

    def test_caps_alternation_and_ties(self):
        rows = [row(f"E{i}", "emerging", "S1" if i < 6 else "S2", f"I{i // 2}") for i in range(8)]
        rows += [row(f"L{i}", "leadership", "S3", f"J{i}", momentum=90 - i) for i in range(3)]
        taken, capped = selection.build_shortlist(rows, self.caps, None, None, 0)
        self.assertEqual(len(taken), 7)
        self.assertEqual(taken[0][0], "E")                        # starts with emerging
        self.assertEqual(taken[1], "L0")                          # then the best leader
        by = {r["symbol"]: r for r in rows}
        sectors = [by[s]["sector"] for s in taken]
        industries = [by[s]["industry"] for s in taken]
        self.assertTrue(all(sectors.count(x) <= 3 for x in sectors))
        self.assertTrue(all(industries.count(x) <= 2 for x in industries))
        self.assertTrue(capped)
        self.assertTrue(all("cap" in by[s] for s in capped))
        again, _ = selection.build_shortlist([dict(r) for r in reversed(rows)], self.caps, None, None, 0)
        self.assertEqual(taken, again)                            # stable: input order never matters

    def test_no_minimum(self):
        self.assertEqual(selection.build_shortlist([row("A", "extended", "S", "I")], self.caps, None, None, 0), ([], []))


def sel(rows):
    return {"rows": rows}


def srow(sym, bucket="emerging", m=70, reasons=("eligible", "data_coverage"), sector="S", industry=None, rank=1):
    return {"symbol": sym, "bucket": bucket, "momentum": m, "reasons": list(reasons), "sector": sector,
            "industry": industry or sym, "pool_rank": rank}


class LiveList(TestCase):
    cfg = selection.config()

    def at(self, minutes):
        return (fixture.at(TODAY, 9, 30) + timedelta(minutes=minutes)).isoformat()

    def test_entry_needs_confirmation_and_exit_needs_persistence(self):
        live = transitions.LiveList.start(TODAY, [srow("A")], self.at(0))
        both = sel([srow("A"), srow("B")])
        transitions.step(live, both, both, self.at(0), self.cfg)
        self.assertEqual(live.members["B"].status, "pending")
        transitions.step(live, both, both, self.at(15), self.cfg)
        self.assertEqual(live.members["B"].status, "new")
        # A slips below the entry test but holds the eased exit test: it stays (hysteresis)
        strict, loose = sel([srow("A", None), srow("B")]), sel([srow("A"), srow("B")])
        transitions.step(live, strict, loose, self.at(30), self.cfg)
        self.assertEqual(live.members["A"].status, "existing")
        # fails both: removed only after remove_minutes
        gone = sel([srow("A", "fading"), srow("B")])
        transitions.step(live, gone, gone, self.at(45), self.cfg)
        self.assertNotEqual(live.members["A"].status, "removed")
        transitions.step(live, gone, gone, self.at(60), self.cfg)
        self.assertEqual(live.members["A"].status, "removed")
        kinds = [e["event"] for e in live.events]
        self.assertEqual(kinds[:2], ["premarket", "pending"])
        self.assertIn("entered", kinds)
        self.assertEqual(kinds[-1], "removed")

    def test_hard_failure_removes_at_once(self):
        live = transitions.LiveList.start(TODAY, [srow("A")], self.at(0))
        bad = sel([srow("A", None, reasons=("not_eligible", "data_coverage"))])
        transitions.step(live, bad, bad, self.at(0), self.cfg)
        self.assertEqual(live.members["A"].status, "removed")

    def test_caps_hold_pending_entries(self):
        live = transitions.LiveList.start(TODAY, [], self.at(0))
        many = sel([srow(f"X{i}", sector="S", industry=f"I{i}", rank=i) for i in range(5)])
        transitions.step(live, many, many, self.at(0), self.cfg)
        transitions.step(live, many, many, self.at(15), self.cfg)
        inside = [m for m in live.members.values() if m.status == "new"]
        self.assertEqual(len(inside), self.cfg["selection"]["shortlist"]["max_per_sector"])
        self.assertTrue(any(m.status == "pending" and "cap" in (m.reason or "") for m in live.members.values()))

    def test_momentum_moves_change_the_status(self):
        live = transitions.LiveList.start(TODAY, [srow("A", m=70)], self.at(0))
        up = sel([srow("A", m=76)])
        transitions.step(live, up, up, self.at(0), self.cfg)
        self.assertEqual(live.members["A"].status, "strengthening")
        down = sel([srow("A", m=64)])
        transitions.step(live, down, down, self.at(15), self.cfg)
        self.assertEqual(live.members["A"].status, "deteriorating")

    def test_saved_and_reloaded(self):
        db = duckdb.connect()
        schema.ensure(db)
        live = transitions.LiveList.start(TODAY, [srow("A")], self.at(0))
        both = sel([srow("A"), srow("B")])
        transitions.step(live, both, both, self.at(0), self.cfg)
        transitions.save(db, live, 1, {"selection": "x"})
        back = transitions.load(db, TODAY)
        self.assertEqual({k: m.status for k, m in back.members.items()}, {k: m.status for k, m in live.members.items()})
        self.assertEqual(back.last_at, live.last_at)
        journal = transitions.journal(db, TODAY)
        self.assertEqual([e["event"] for e in journal], ["premarket", "pending"])
        self.assertTrue(journal[0]["at"].endswith("+05:30"))


class Workspace(TestCase):
    @classmethod
    def setUpClass(cls):
        from market_pulse.intelligence import engine
        cls.db = fixture.database()
        cls.published = api.Published()
        now = {"v": fixture.at(TODAY, 8, 0)}
        cls.now = now
        cls.eng = engine.Engine(cls.db, published=cls.published, clock=lambda: now["v"],
                                row_reader=fixture.intraday_reader())
        cls.eng.step()

    def get(self, path, **args):
        code, body = api.handle(path, {k: [v] for k, v in args.items()}, TODAY, self.published)
        return code, json.loads(body)

    def test_workspace_follows_the_date_picker(self):
        sessions = self.published.pick("daily", TODAY).result.inputs.panel.sessions
        code, now = self.get("/api/rotation/workspace")
        self.assertEqual(code, 200)
        self.assertEqual(now["session"], fixture.END.isoformat())
        past = sessions[-6]
        code, old = self.get("/api/rotation/workspace", date=past.isoformat())
        self.assertEqual((code, old["session"], old["workspace"]["row"]["pre_session"]),
                         (200, past.isoformat(), sessions[-7].isoformat()))
        self.assertIsNotNone(old["workspace"]["snapshot"]["snapshot_id"])   # that session's stored snapshot
        weekend = fixture.END + timedelta(days=1)
        code, sat = self.get("/api/rotation/workspace", date=weekend.isoformat())
        self.assertEqual(sat["session"], fixture.END.isoformat())          # newest session on or before it
        code, _ = self.get("/api/rotation/workspace", date="2020-01-01")
        self.assertEqual(code, 404)
        self.assertEqual(self.get("/api/rotation/workspace", date="04-12-2026")[0], 400)

    def test_replies_are_cached_and_pinned_to_the_generation(self):
        a = api.handle("/api/rotation/workspace", {}, TODAY, self.published)[1]
        b = api.handle("/api/rotation/workspace", {}, TODAY, self.published)[1]
        self.assertEqual(a, b)
        self.assertEqual(json.loads(a)["meta"]["snapshot_id"], self.published.pick("daily", TODAY).snap.snapshot_id)

    def test_prepared_only_answers_from_what_the_engine_built(self):
        """Relative Strength (MPZ finding 3): ?prepared=1 never builds on the request thread. A row the engine has
        not warmed answers 503 {"prepared": false}; the same request answers 200 once that row is built."""
        bundle = self.published.pick("daily", TODAY)
        sessions = bundle.result.inputs.panel.sessions
        code, latest = self.get("/api/rotation/workspace", clock="daily", date=fixture.END.isoformat(), prepared="1")
        self.assertEqual(code, 200)                                        # the engine warms the newest rows
        self.assertEqual(latest["meta"]["snapshot_id"], bundle.snap.snapshot_id)
        self.assertEqual((latest["meta"]["clock"], latest["meta"]["provisional"]), ("daily", False))
        cold = sessions[-12].isoformat()                                   # never warmed (only the last 5 are)
        t = bundle.row_of(sessions[-12])
        self.assertIsNone(bundle.cached(("workspace", t)))
        code, body = self.get("/api/rotation/workspace", clock="daily", date=cold, prepared="1")
        self.assertEqual((code, body["prepared"], body["session"]), (503, False, cold))
        self.assertIsNone(bundle.cached(("workspace", t)), "prepared=1 built nothing")
        self.assertEqual(self.get("/api/rotation/workspace", clock="daily", date=cold)[0], 200)   # the old path builds
        code, body = self.get("/api/rotation/workspace", clock="daily", date=cold, prepared="1")
        self.assertEqual(code, 200)

    def test_atlas_target_names_the_daily_snapshot_row(self):
        """Relative Strength (MPZ finding 1): the Atlas map's target names the daily Rotation snapshot row it is for,
        so the chart can pair the map with the workspace reply whose meta names the same row."""
        bundle = self.published.pick("daily", TODAY)
        target = self.eng.atlas_target(bundle.snap.session)
        self.assertEqual(target["daily_snapshot_id"], bundle.snap.snapshot_id)
        self.assertIsInstance(target["daily_snapshot_id"], int)
        self.assertIsNone(self.eng.atlas_target(bundle.snap.session - timedelta(days=1))["daily_snapshot_id"])

    def test_stock_intel_contributions_add_up(self):
        sym = self.published.pick("daily", TODAY).result.inputs.panel.symbols[3]
        code, body = self.get(f"/api/rotation/stock-intel/{sym}")
        self.assertEqual(code, 200)
        st = body["stock"]
        for name, wf in st["waterfall"].items():
            parts = [p["contribution"] for p in wf["parts"] if p["contribution"] is not None]
            if wf["score"] is not None and parts:
                self.assertAlmostEqual(50 + sum(parts), wf["score"], delta=0.2, msg=name)
        self.assertIn("group's score", st["group"]["note"])
        self.assertEqual(self.get("/api/rotation/stock-intel/NOPE")[0], 404)

    def test_group_view(self):
        gid = self.published.pick("daily", TODAY).result.evidence["sector"].ids[0]
        code, body = self.get(f"/api/rotation/group/{gid}")
        self.assertEqual(code, 200)
        g = body["group"]
        self.assertEqual(len(g["series"]), 21)
        valid = [m for m in g["members"] if m["contribution"] is not None]
        self.assertEqual(len(valid), g["concentration"]["valid"])

    def test_radar_range_uses_completed_sessions_only(self):
        res = self.published.pick("daily", TODAY).result
        t = res.inputs.panel.T - 1
        a = board.radar_range(res, "sector", t)
        saved = res.evidence["sector"].values["rs_20"][t].copy()
        try:
            res.evidence["sector"].values["rs_20"][t] = 9.9     # the reading in view never moves its own axes
            self.assertEqual(board.radar_range(res, "sector", t), a)
        finally:
            res.evidence["sector"].values["rs_20"][t] = saved



class WorkspaceIntraday(TestCase):
    """Its own engine and database: the intraday step changes what Auto serves."""
    setUpClass = classmethod(Workspace.setUpClass.__func__)
    get = Workspace.get

    def test_intraday_live_list_and_clock(self):
        self.now["v"] = fixture.at(TODAY, 9, 31)
        self.assertEqual(self.eng.step()["intraday"], "published")
        code, body = self.get("/api/rotation/workspace")
        self.assertEqual(body["clock"]["served"], "intraday")
        w = body["workspace"]
        self.assertTrue(w["row"]["provisional"])
        self.assertEqual(w["row"]["pre_session"], fixture.END.isoformat())
        self.assertIsNotNone(w["candidates"]["live"])
        self.assertEqual(w["candidates"]["premarket_shortlist"],
                         self.published.pick("daily", TODAY).selection_at(self.published.pick("daily", TODAY).snap.row)["shortlist"])
        self.assertEqual(w["impulse"]["status"], "unavailable")  # the fixture reader has no slot closes
        # a past date is still the completed reading
        code, past = self.get("/api/rotation/workspace", date=fixture.END.isoformat())
        self.assertEqual(past["clock"]["served"], "daily")


class Clock(TestCase):
    def test_daily_supersedes_same_session_intraday(self):
        class B:
            def __init__(self, clock, session):
                self.snap = type("S", (), {"clock": clock, "session": session, "provisional": clock == "intraday"})()
        p = api.Published()
        p.bundles = {"intraday": B("intraday", TODAY), "daily": B("daily", TODAY - timedelta(days=3))}
        self.assertEqual(p.pick("auto", TODAY).snap.clock, "intraday")
        p.bundles["daily"] = B("daily", TODAY)
        self.assertEqual(p.pick("auto", TODAY).snap.clock, "daily")
        self.assertEqual(p.pick("intraday", TODAY).snap.clock, "intraday")


class Impulse(TestCase):
    def test_a_market_wide_move_is_not_an_impulse(self):
        N, slots = 30, 4
        prev = np.full(N, 100.0)
        close = np.tile(np.linspace(101, 104, slots)[:, None], (1, N))      # every stock moves alike
        a = impulse.stock_atoms(close, prev, np.ones(N), None, slots - 1, 2)
        self.assertTrue(np.allclose(a["relative_today"], 0))
        self.assertTrue(np.allclose(a["acceleration"], 0))

    def test_missing_inputs_reduce_or_suppress(self):
        w = {"relative_today": 0.35, "breadth_today": 0.25, "directional_volume": 0.2, "acceleration": 0.1, "price_oi": 0.1}
        atoms = {k: np.array([0.01]) for k in w}
        scales = {k: 0.01 for k in w}
        full = impulse._score(atoms, scales, w, ["relative_today"], 0.6, 2, 0)
        self.assertIsNotNone(full["score"])
        self.assertEqual(full["coverage"], 1.0)
        atoms["price_oi"] = np.array([np.nan])
        part = impulse._score(atoms, scales, w, ["relative_today"], 0.6, 2, 0)
        self.assertIn("reduced model", part["note"])
        self.assertAlmostEqual(sum(part["effective_weights"].values()), 1.0, places=2)
        atoms["relative_today"] = np.array([np.nan])
        self.assertIsNone(impulse._score(atoms, scales, w, ["relative_today"], 0.6, 2, 0)["score"])


class Redirect(TestCase):
    def test_old_rotation_links_land_on_the_tab(self):
        self.assertEqual(rotation_location({}), "/#rotation")
        self.assertEqual(rotation_location({"clock": ["daily"], "date": ["2026-12-03"]}),
                         "/#rotation?day=live|2026-12-03&clk=daily")
        self.assertEqual(rotation_location({"date": ["x<y"], "clock": ["bad"]}), "/#rotation")


class PeerConfirmation(TestCase):
    """Plan B4: a stock's group breadth tests count its peers only (leave-one-out) and need a minimum peer count;
    the group's own breadth keeps every member."""

    @classmethod
    def setUpClass(cls):
        cls.db = fixture.database()
        cls.result = compute.run(compute.load_inputs(cls.db, fixture.END))
        cls.t = cls.result.inputs.panel.T - 1
        cls.cfg = selection.config()

    def test_peer_breadth_leaves_the_stock_out(self):
        r, t = self.result, self.t
        out = selection.evaluate(r, t, self.cfg)
        rs20 = r.feats.values["rs_market_20"][t]
        valid = r.eligible[t] & np.isfinite(rs20)
        index = {s: j for j, s in enumerate(r.inputs.panel.symbols)}
        checked = 0
        for row in out["rows"]:
            if row["group_level"] is None or row["group_peers"] is None:
                continue
            ev = r.evidence[row["group_level"]]
            members = ev.matrix_at(t)[ev.ids.index(row["group_id"])].astype(bool)
            j = index[row["symbol"]]
            peers = members & valid
            peers[j] = False                                              # the stock never confirms itself
            self.assertEqual(row["group_peers"], int(peers.sum()), row["symbol"])
            if peers.sum() >= self.cfg["selection"]["common"]["min_confirming_peers"]:
                self.assertAlmostEqual(row["group_peer_breadth_pct"], round(100 * (rs20[peers] > 0).mean(), 2), places=2)
                checked += 1
            else:
                self.assertIsNone(row["group_peer_breadth_pct"])
                self.assertIn("too_few_peers_to_confirm", row["reasons"])
        self.assertGreater(checked, 20)
        g = r.evidence["sector"]                                          # the group's breadth keeps every member
        k = int(np.nanargmax(g.values["valid_members"][t]))
        members = g.matrix_at(t)[k].astype(bool) & valid
        self.assertAlmostEqual(g.values["breadth_20"][t, k], (rs20[members] > 0).mean())

    def test_too_few_peers_cannot_confirm(self):
        cfg = deepcopy(self.cfg)
        cfg["selection"]["common"]["min_confirming_peers"] = 10 ** 6
        out = selection.evaluate(self.result, self.t, cfg)
        self.assertFalse(any(r["bucket"] in ("leadership", "emerging", "early_observation") for r in out["rows"]))
        self.assertTrue(all("too_few_peers_to_confirm" in r["reasons"] for r in out["rows"] if r["group_level"]))

    def test_peer_breadth_change_matches_a_direct_count(self):
        r, t = self.result, self.t
        out = selection.evaluate(r, t, self.cfg)
        rs20 = r.feats.values["rs_market_20"]
        legacy = r.evidence["sector"].matrix.ndim == 2
        index = {s: j for j, s in enumerate(r.inputs.panel.symbols)}
        checked = 0
        for row in out["rows"]:
            if row["group_level"] is None or row["group_peer_breadth_change_pp"] is None:
                continue
            ev = r.evidence[row["group_level"]]
            g = ev.ids.index(row["group_id"])
            now_m, then_m = ev.matrix_at(t)[g].astype(bool), ev.matrix_at(t - 5)[g].astype(bool)
            cohort = now_m & then_m & r.eligible[t] & np.isfinite(rs20[t]) & np.isfinite(rs20[t - 5])
            if not legacy:
                cohort &= r.eligible[t - 5]
            cohort[index[row["symbol"]]] = False
            expected = ((rs20[t][cohort] > 0).mean() - (rs20[t - 5][cohort] > 0).mean()) * 100
            self.assertAlmostEqual(row["group_peer_breadth_change_pp"], round(expected, 2), places=2, msg=row["symbol"])
            checked += 1
        self.assertGreater(checked, 20)
