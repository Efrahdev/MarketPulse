"""Latest-only release (atlas_latest): the published map holds exactly the latest completed freeze, with the same
values, key and model version as the last row of the ten-freeze map. Numpy only."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "tests")]

import atlas_latest_check as chk  # noqa: E402
from market_pulse.intelligence import atlas, atlas_inputs, atlas_latest  # noqa: E402
from test_atlas import synthetic  # noqa: E402

AT = datetime(2026, 12, 11, 21, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def resolved(P, c):
    """A published cell with its interned reason and category texts written out (tables differ by layout)."""
    rs, cs = P["reasons"], P["categories"]
    return c[:6] + [rs[c[6]] if c[6] is not None else None, rs[c[7]] if c[7] is not None else None,
                    cs[c[8]] if c[8] is not None else None] + c[9:]


class LatestOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = synthetic()
        cls.full = json.loads(atlas.encode(atlas.build(cls.m, published_at=AT, effective=atlas_inputs.effective_time)))
        cls.prepared = atlas_latest.prepare(cls.m, effective=atlas_inputs.effective_time)
        cls.P = json.loads(cls.prepared.body_at(AT))

    def test_exactly_the_latest_completed_freeze(self):
        self.assertEqual(len(self.P["freezes"]), 1)
        self.assertEqual(self.P["baseline"], 0)
        self.assertEqual(self.P["freezes"][0], self.full["freezes"][-1])
        self.assertEqual(self.P["freezes"][0]["session"], str(self.m.sessions[-1]))
        self.assertTrue(all(len(seq) == 1 for seq in self.P["cells"].values()))
        self.assertTrue(all(len(pts) == 1 for pts in self.P["sector_points"].values()))
        self.assertEqual(self.P["published_at"], AT.isoformat())

    def test_values_are_the_last_row_of_the_ten_freeze_map(self):
        F = self.full
        want = {s: seq[-1] for s, seq in F["cells"].items() if seq[-1][4]}
        self.assertEqual(set(self.P["cells"]), set(want))
        for s, seq in self.P["cells"].items():
            self.assertEqual(resolved(self.P, seq[0]), resolved(F, want[s]), s)
        ids = sorted({c[4] for c in want.values()})
        self.assertEqual([x["id"] for x in self.P["sectors"]], ids)
        for g in ids:
            self.assertEqual(self.P["sector_points"][g][0], F["sector_points"][g][-1], g)
        self.assertEqual(self.P["stocks"], [x for x in F["stocks"] if x["sym"] in want])
        for k in ("contract", "model", "source", "columns", "states"):
            self.assertEqual(self.P[k], F[k], k)

    def test_latest_freeze_counts_equal_the_ten_freeze_map(self):
        self.assertEqual(chk.counts(self.P), chk.counts(self.full))

    def test_same_key_model_version_and_skip_rule(self):
        self.assertEqual(self.prepared.key, (atlas.code_version(), self.m.fingerprint))
        self.assertEqual(self.prepared.key, atlas.prepare(self.m).key)
        self.assertEqual(self.prepared.meta["freezes"], 1)
        again = atlas_latest.prepare(self.m, current_key=self.prepared.key)
        self.assertTrue(again.skip)
        self.assertIsNone(again.template)

    def test_pause_is_honoured_and_changes_nothing(self):
        calls = []
        p = atlas_latest.prepare(self.m, effective=atlas_inputs.effective_time, pause=lambda: calls.append(1))
        self.assertTrue(calls)
        self.assertEqual(p.body_at(AT), self.prepared.body_at(AT))

    def test_the_engine_publishes_the_latest_only_map(self):
        src = (ROOT / "src/market_pulse/intelligence/engine.py").read_text(encoding="utf-8")
        self.assertIn("atlas_latest.prepare(", src)
        self.assertNotIn("atlas.prepare(", src)
        self.assertIn("session=session)", src)          # the target session is passed to the input guard

    def test_the_engine_starts_the_map_before_the_slow_post_publication_work(self):
        """Candidate 24 (no DuckDB here; the DuckDB cold test is EngineOffTheLock): in Engine.daily the map's
        Atlas share runs right after the daily gate, before the workspace warm-up, the volume-profile pre-warm and
        (in _step) the intraday refresh; the end of the step runs it only when the daily step did not."""
        import ast
        src = (ROOT / "src/market_pulse/intelligence/engine.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        engine = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Engine")
        body = {f.name: ast.get_source_segment(src, f) for f in engine.body if isinstance(f, ast.FunctionDef)}
        daily = body["daily"]
        gate, start = daily.index("self.atlas.daily_gate("), daily.index("self.atlas_now(conn)")
        self.assertLess(gate, start)
        self.assertLess(start, daily.index("self.warm(self.daily_bundle"))
        self.assertLess(start, daily.index("self.warm_profile("))
        step = body["_step"]
        self.assertLess(step.index("self.atlas_stepped = False"), step.index("self.daily(conn)"))
        self.assertLess(step.index("self.daily(conn)"), step.index("self.intraday(conn)"))
        self.assertLess(step.index("self.intraday(conn)"), step.index("if not self.atlas_stepped:"))
        self.assertEqual(step.count("self.atlas_step("), 0)       # only through atlas_now, once per step
        self.assertIn("self.atlas_stepped = True", body["atlas_now"])


class InputsEndOnTheTarget(unittest.TestCase):
    """Finalised inputs must be non-empty and end on the target session, before any compute or identical-key skip."""

    @classmethod
    def setUpClass(cls):
        cls.m = synthetic(N=24, seed=4)
        cls.last = cls.m.sessions[-1]

    def test_matching_session_publishes(self):
        p = atlas_latest.prepare(self.m, session=self.last)
        self.assertEqual(p.meta["last_session"], str(self.last))
        self.assertEqual(json.loads(p.body_at(AT))["freezes"][0]["session"], str(self.last))

    def test_inputs_ending_before_the_target_are_refused(self):
        with self.assertRaises(atlas_latest.TargetMismatch) as cm:
            atlas_latest.prepare(self.m, session=self.last + timedelta(days=3))
        self.assertIn(f"end on {self.last}", str(cm.exception))

    def test_inputs_ending_after_the_target_are_refused(self):
        with self.assertRaises(atlas_latest.TargetMismatch):
            atlas_latest.prepare(self.m, session=self.m.sessions[-2])

    def test_empty_inputs_are_refused(self):
        from dataclasses import replace
        with self.assertRaises(atlas_latest.TargetMismatch) as cm:
            atlas_latest.prepare(replace(self.m, sessions=()), session=self.last)
        self.assertIn("empty", str(cm.exception))

    def test_the_identical_key_skip_cannot_pass_a_wrong_date(self):
        key = (atlas.code_version(), self.m.fingerprint)
        self.assertTrue(atlas_latest.prepare(self.m, current_key=key, session=self.last).skip)
        with self.assertRaises(atlas_latest.TargetMismatch):
            atlas_latest.prepare(self.m, current_key=key, session=self.last + timedelta(days=3))


if __name__ == "__main__":
    unittest.main()
