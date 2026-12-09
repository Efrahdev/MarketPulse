"""Rotation intelligence end to end on synthetic NSE data: causality, roll-up additivity, incremental intraday
parity, point-in-time delivery, atomic publishing, the API and the engine's two clocks."""
from dataclasses import replace
from datetime import date
from pathlib import Path
import json
import sys
from unittest import TestCase

import duckdb
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse.intelligence import api, availability, compute, engine, schema, snapshots

import rotation_fixture as fixture

TODAY = date(2026, 12, 7)           # the session after fixture.END
LEVELS = ("market", "macro", "sector", "industry")


def same(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return a.shape == b.shape and np.allclose(a, b, equal_nan=True, rtol=1e-9, atol=1e-12)


class Pipeline(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = fixture.database()
        cls.inputs = compute.load_inputs(cls.db, fixture.END)
        cls.result = compute.run(cls.inputs)

    def test_panel_is_point_in_time(self):
        self.assertEqual(self.inputs.panel.T, fixture.SESSIONS)
        early = compute.load_inputs(self.db, fixture.END, "daily").panel
        self.assertEqual(early.sessions[-1], fixture.END)
        # at 09:00 on the next session the reports of END are not yet usable
        before_open = compute.panel_mod.load_daily(self.db, self.inputs.panel.symbols, fixture.END,
                                                   fixture.at(TODAY, 9, 0))
        self.assertEqual(before_open.sessions[-1], availability.previous_session(fixture.END))

    def test_scores_exist_where_history_allows(self):
        r = self.result
        sector = r.group["sector"]["momentum"][-1]
        self.assertGreater(np.isfinite(sector).sum(), 5)
        self.assertTrue(np.isnan(r.feats.values["rs_market_60"][-1]).all())   # 40 sessions: honestly missing
        self.assertTrue(r.eligible[-1].sum() > 150)

    def test_causal_parity_with_a_replay(self):
        """Every row of the full run equals the last row of a run that only saw sessions up to it."""
        full = self.result
        for k in (12, 27):
            panel = self.inputs.panel.through(k)
            sub = compute.run(replace(self.inputs, panel=panel, session=panel.sessions[-1],
                                      decision_time=availability.daily_decision_time(panel.sessions[-1])))
            for name, value in full.feats.values.items():
                self.assertTrue(same(value[k], sub.feats.values[name][-1]), f"feature {name} row {k}")
            for name, value in full.stock.items():
                if isinstance(value, np.ndarray) and value.ndim == 2:
                    self.assertTrue(same(value[k], sub.stock[name][-1]), f"stock score {name} row {k}")
            for level in LEVELS:
                for name, value in full.group[level].items():
                    if isinstance(value, np.ndarray) and value.ndim == 2:
                        self.assertTrue(same(value[k], sub.group[level][name][-1]), f"{level} {name} row {k}")
                self.assertEqual(full.states[level][0][k], sub.states[level][0][-1])
            for level in ("macro", "sector", "industry"):
                sc, ev = full.group[level], full.evidence[level]
                replay, _ = compute.rotation.signals(sc, ev, full.states[level][0], through=k)
                key = lambda s: (s.group_id, s.opened, s.status, s.confirmed, s.closed)
                self.assertEqual(sorted(map(key, replay)), sorted(map(key, sub.signals[level])))

    def test_sufficient_statistics_roll_up(self):
        ev = self.result.evidence
        for child, parent in (("industry", "sector"), ("sector", "macro")):
            for feature, stats in ev[parent].stats.items():
                for g, gid in enumerate(ev[parent].ids):
                    kids = [i for i, cid in enumerate(ev[child].ids) if ev[child].parent[cid] == gid]
                    for part in ("n", "sum", "sumsq"):
                        total = ev[child].stats[feature][part][:, kids].sum(axis=1)
                        self.assertTrue(np.allclose(total, stats[part][:, g]), f"{feature} {part} {gid}")
        for feature, stats in ev["market"].stats.items():
            for part in ("n", "sum", "sumsq"):
                self.assertTrue(np.allclose(ev["sector"].stats[feature][part].sum(axis=1), stats[part][:, 0]))

    def test_ledger_breadth_is_point_in_time_and_reconciles(self):
        from market_pulse.intelligence import board
        result = self.result
        for t in (12, 27, self.inputs.panel.T - 1):
            for level in ("sector", "industry"):
                strip = board._breadth_strip(result, t, level=level)
                ev = result.evidence[level]
                lo = max(0, t - 9)
                self.assertEqual(strip["days"], [s.isoformat() for s in self.inputs.panel.sessions[lo:t + 1]])
                self.assertEqual(len(strip["rows"]), len(ev.ids))
                for g, row in enumerate(strip["rows"]):
                    self.assertEqual(row["id"], ev.ids[g])
                    self.assertEqual(row["breadth"], [board.pct(ev.values["breadth_20"][k, g], 1) for k in range(lo, t + 1)])
                    self.assertEqual(row["thin"], [bool(result.group[level]["thin"][k, g]) for k in range(lo, t + 1)])
                    self.assertEqual(row["valid"][-1], int(ev.values["valid_members"][t, g]))
                    self.assertEqual(row["eligible"][-1], int(ev.values["eligible_members"][t, g]))
                    expected = board.pct(ev.values["breadth_20"][lo - 1, g], 1) if lo > 0 and not result.group[level]["thin"][lo - 1, g] else None
                    self.assertEqual(row["previous"], expected)
                self.assertEqual(board.market_block(result, t)["valid_relative_20"], int(result.evidence["market"].values["valid_members"][t, 0]))

    def intraday_inputs(self):
        return compute.load_inputs(self.db, TODAY, "intraday", fixture.at(TODAY, 11, 31), fixture.intraday_reader())

    def test_incremental_intraday_equals_full(self):
        inputs = self.intraday_inputs()
        incremental = compute.run(inputs, reuse=self.result)
        full = compute.run(inputs)
        self.assertTrue(incremental.timings["incremental"])
        self.assertFalse(full.timings["incremental"])
        for name, value in full.stock.items():
            if isinstance(value, np.ndarray):
                self.assertTrue(same(value, incremental.stock[name]), f"stock {name}")
        for level in LEVELS:
            for name, value in full.group[level].items():
                if isinstance(value, np.ndarray):
                    self.assertTrue(same(value, incremental.group[level][name]), f"{level} {name}")
            self.assertEqual(full.states[level], incremental.states[level])

    def test_intraday_reuses_the_daily_panel_in_memory(self):
        from_db = self.intraday_inputs().panel
        reused = compute.load_inputs(self.db, TODAY, "intraday", fixture.at(TODAY, 11, 31), fixture.intraday_reader(),
                                     base=self.inputs.panel).panel
        self.assertEqual(reused.sessions, from_db.sessions)
        for name in compute.panel_mod.ARRAYS:
            self.assertTrue(same(getattr(reused, name), getattr(from_db, name)), name)
        self.assertEqual(self.inputs.panel.T, fixture.SESSIONS)  # the daily panel itself is not changed

    def test_delivery_is_lagged_on_the_provisional_row(self):
        r = compute.run(self.intraday_inputs(), reuse=self.result)
        p = r.inputs.panel
        self.assertTrue(p.provisional)
        self.assertTrue(np.isnan(p.delivery_qty[-1]).all())            # not known until NSE publishes it
        for fid in ("delivery_surprise", "directional_delivery_5"):
            self.assertIn(fid, r.feats.lagged)
            self.assertTrue(same(r.feats.values[fid][-1], r.feats.values[fid][-2]))
        snap = snapshots.build(r, p.T - 1, clock="intraday")
        self.assertTrue(snap.provisional)

    def test_publish_is_atomic(self):
        conn = duckdb.connect()
        schema.ensure(conn)
        snap = snapshots.build(self.result, self.inputs.panel.T - 1, clock="daily")
        first = snapshots.publish(conn, snap, snapshots.signal_rows(self.result, self.inputs.panel.sessions))
        count = lambda: (conn.execute("SELECT count(*) FROM intel.snapshot").fetchone()[0],
                         conn.execute("SELECT count(*) FROM intel.snapshot_entity").fetchone()[0])
        before = count()
        broken = replace(snap, entities=snap.entities + [{"type": "stock", "id": "BAD", "parent": None,
                                                           "payload": {"x": float("nan")}}])
        with self.assertRaises(ValueError):
            snapshots.publish(conn, broken)
        self.assertEqual(count(), before)
        self.assertEqual(conn.execute("SELECT snapshot_id FROM intel.current_snapshot WHERE clock='daily'").fetchone()[0],
                         first)
        again = snapshots.build(self.result, self.inputs.panel.T - 1, clock="daily")
        second = snapshots.publish(conn, again)
        self.assertEqual(again.summary["correction_of"], first)
        self.assertEqual(conn.execute("SELECT count(*) FROM intel.snapshot").fetchone()[0], 2)  # both kept
        self.assertEqual(conn.execute("SELECT snapshot_id FROM intel.current_snapshot").fetchone()[0], second)

    def test_api_serves_the_published_bundle(self):
        snap = snapshots.build(self.result, self.inputs.panel.T - 1, clock="daily")
        published = api.Published()
        published.put(api.Bundle(snap, self.result))
        sector = next(e["id"] for e in snap.entities if e["type"] == "sector")
        for path in ("overview", "map", "sectors", "signals", "opportunities", "data-health", "model-info",
                     "research", f"sectors/{sector}", f"explain/{sector}", f"history/{sector}",
                     f"constituents/{sector}", "stocks/RELIANCE", "contributions/RELIANCE"):
            code, body = api.handle("/api/rotation/" + path, {}, fixture.END, published)
            self.assertEqual(code, 200, path)
            json.loads(body)
        self.assertEqual(api.handle("/api/rotation/stocks/NOPE", {}, fixture.END, published)[0], 404)
        self.assertEqual(api.handle("/api/rotation/nope", {}, fixture.END, published)[0], 404)
        first = api.handle("/api/rotation/overview", {}, fixture.END, published)[1]
        self.assertIs(api.handle("/api/rotation/overview", {}, fixture.END, published)[1], first)  # served from memory


class EngineClocks(TestCase):
    def test_daily_then_intraday(self):
        db = fixture.database()
        now = {"v": fixture.at(TODAY, 8, 0)}
        published = api.Published()
        eng = engine.Engine(db, published=published, clock=lambda: now["v"], row_reader=fixture.intraday_reader())
        done = eng.step()
        self.assertEqual(done, {"daily": f"published {fixture.SESSIONS}", "intraday": "closed"}, done)
        self.assertEqual(eng.step()["daily"], "unchanged")
        replayed, total = db.execute("""SELECT sum(replayed::INT), count(*) FROM intel.snapshot
                                        WHERE clock='daily'""").fetchone()
        self.assertEqual((replayed, total), (fixture.SESSIONS - 1, fixture.SESSIONS))  # END was built before its decision time
        code, body = api.handle("/api/rotation/overview", {}, TODAY, published)
        self.assertEqual(code, 200)

        now["v"] = fixture.at(TODAY, 11, 31)
        self.assertEqual(eng.step()["intraday"], "published")
        self.assertEqual(eng.step()["intraday"], "unchanged")
        code, body = api.handle("/api/rotation/overview", {}, TODAY, published)
        self.assertEqual(code, 200)
        self.assertTrue(published.pick("auto", TODAY).snap.provisional)
        self.assertEqual(published.pick("daily", TODAY).snap.session, fixture.END)
        stock = db.execute("""SELECT max(length(payload)) FROM intel.snapshot_entity JOIN intel.snapshot USING (snapshot_id)
                              WHERE clock='intraday' AND entity_type='stock'""").fetchone()[0]
        self.assertLess(stock, 400)   # intraday stock rows keep scores only
        self.assertEqual(db.execute("SELECT count(*) FROM intel.engine_run WHERE status='failed'").fetchone()[0], 0)
        status = eng.status()
        self.assertEqual((status["stage"], status["last_error"], status["failures"]), ("current", None, 0))
        self.assertIsNotNone(status["last_success_ist"])
        self.assertTrue(eng.run_now()["queued"])   # no thread started here: only the wake flag is set
        self.assertTrue(eng.wake.is_set())

    def test_intraday_waits_for_the_previous_session(self):
        db = fixture.database(end=date(2026, 12, 3), count=30)
        published = api.Published()
        eng = engine.Engine(db, published=published, clock=lambda: fixture.at(TODAY, 11, 31),
                            row_reader=fixture.intraday_reader())
        self.assertEqual(eng.step()["intraday"], "waiting for previous session")
        self.assertIn("waits for NSE files", published.status["detail"])
