"""Step 27: the dashboard's Signals tab. The view model is checked with node; the tab is checked to be registered,
served, and to read only the read-only /api/signals routes."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src/market_pulse/web/static/legacy"
NODE = shutil.which("node")

EVENING = {
    "session": "2026-12-11", "published_at": "2026-12-11T17:00:00+00:00", "sha256": "x", "verified": True,
    "body": {
        "engine": "rulebook-v3.0:abc",
        "decision": {"equity": 10_234_567.0, "drawdown": 0.021, "allowed_exposure": 0.6, "binding": "crash",
                     "stress_state": "normal", "data_ok": True, "due_sleeve": 2,
                     "caps": {"crash": {"cap": 0.6, "why": "beta 1.1"}, "volatility": {"cap": 0.85, "why": "v"},
                              "stress": {"cap": 1.0, "why": "normal"}, "drawdown": {"cap": 1.0, "why": "level 0"}}},
        "orders": [{"side": "buy", "security_id": "I2", "symbol": "BBB", "shares": 50, "planned_value": 60000.0,
                    "rank": 2, "lane": "B", "reason": "new entry"},
                   {"side": "sell", "security_id": "I9", "symbol": "ZZZ", "shares": 10, "planned_value": 9000.0,
                    "rank": None, "lane": None, "reason": "left the top 20"},
                   {"side": "buy", "security_id": "I1", "symbol": "AAA", "shares": 20, "planned_value": 80000.0,
                    "rank": 1, "lane": "A", "reason": "new entry"}],
        "ranked": [{"rank": 1, "security_id": "I1", "symbol": "AAA", "lane": "A", "fresh": "fresh", "h40_score": 0.4,
                    "episodes": 7, "median_traded_value": 5e8, "quadrant": "Leading", "ed20": 0.0123},
                   {"rank": 2, "security_id": "I2", "symbol": "BBB", "lane": "B", "fresh": None, "h40_score": 0.3,
                    "episodes": 6, "median_traded_value": 3e8},
                   {"rank": 3, "security_id": "I3", "symbol": "CCC", "lane": "C", "fresh": None, "h40_score": 0.2,
                    "episodes": 5, "median_traded_value": 2e8, "nested": {"x": 1}}],
        "watch": [], "skipped": [], "notes": ["one note"],
    },
}
CHALLENGERS = {"books": {"live": {"cagr": 0.12, "max_drawdown": 0.08},
                         "C5": {"cagr": 0.16, "max_drawdown": 0.085, "cagr_minus_live": 0.04, "max_drawdown_minus_live": 0.005},
                         "C1": {"cagr": 0.10, "max_drawdown": 0.12, "cagr_minus_live": -0.02, "max_drawdown_minus_live": 0.04},
                         "C2_neither": {"cagr": 0.05, "max_drawdown": 0.1, "cagr_minus_live": -0.07},
                         "C8": {"cagr": None, "max_drawdown": None, "note": "unknown"}},
               "promotion": {"verdicts": [{"book": "C5", "status": "failed the first window"},
                                          {"book": "C1", "status": "first window not complete"}],
                             "family_check": {"books": ["C5", "C1"], "best": "C5", "p": 0.4}},
               "notes": ["n"]}
MATCHED = [{"lens": "accumulation_joint_state", "horizon": 20, "estimate": 0.01, "se": 0.002, "p_adjusted": 0.01,
            "dates": 300, "effective_dates": 120.0, "pairs_matched": 900, "keys": ["sector", "lane"],
            "underpowered": False},
           {"lens": "oi_only_upper_half", "horizon": 5, "estimate": 0.001, "se": 0.002, "p_adjusted": 0.6,
            "dates": 300, "effective_dates": 200.0, "pairs_matched": 700, "keys": [], "underpowered": True}]

SCRIPT = r"""
const M = await import(process.argv[2]);
const [ev, ch, mt] = JSON.parse(process.argv[3]);
const head = M.headline(ev, '2026-12-12');
const out = {
  head: { age: head.age, stale: head.stale, binding: head.binding, buys: head.buys, sells: head.sells,
          caps: head.caps.map((c) => [c.key, c.binding]), verified: head.verified },
  orders: M.orders(ev).map((o) => o.symbol),
  laneB: M.shortlist(ev, { lane: 'B' }).map((r) => r.symbol),
  labels: M.shortlist(ev)[0].labels.map((l) => l.key),
  labels3: M.shortlist(ev)[2].labels.map((l) => l.key),
  counts: M.laneCounts(ev),
  ch: M.challengers(ch).rows.map((r) => [r.name, r.status]),
  fam: M.challengers(ch).family.best,
  mt: M.matched(mt).map((r) => [r.lens, r.signal, r.underpowered]),
  money: [M.rupees(10234567), M.rupees(250000), M.rupees(-9000), M.rupees(null)],
  pcts: [M.pct(0.6, 0), M.signedPct(-0.0123, 2), M.pts(0.04), M.pct(NaN)],
  stale: M.headline({ ...ev, session: '2026-12-01' }, '2026-12-12').stale,
};
console.log(JSON.stringify(out));
"""


@unittest.skipIf(NODE is None, "node is not installed")
class ViewModel(unittest.TestCase):
    def test_view_model(self):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "check.mjs"
            script.write_text(SCRIPT)
            res = subprocess.run([NODE, str(script), (STATIC / "js/signals_model.js").as_uri(),
                                  json.dumps([EVENING, CHALLENGERS, MATCHED])],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        got = json.loads(res.stdout)
        self.assertEqual(got["head"]["age"], 1)
        self.assertFalse(got["head"]["stale"])
        self.assertTrue(got["stale"])
        self.assertEqual(got["head"]["binding"], "Crash cap (beta)")
        self.assertEqual((got["head"]["buys"], got["head"]["sells"]), (2, 1))
        self.assertEqual(got["head"]["caps"][0], ["crash", True])           # tightest first, marked binding
        self.assertEqual(got["orders"], ["ZZZ", "AAA", "BBB"])            # sells first, then buys by rank
        self.assertEqual(got["laneB"], ["BBB"])
        self.assertEqual(got["labels"], ["quadrant", "ed20"])             # logged extras only, no core fields
        self.assertEqual(got["labels3"], [])                              # nested objects are not shown
        self.assertEqual(got["counts"], {"A": 1, "B": 1, "C": 1})
        self.assertEqual(got["ch"][0], ["live", "live book"])
        self.assertEqual(got["ch"][1], ["C5", "failed the first window"])
        self.assertIn(["C2_neither", "control"], got["ch"])
        self.assertEqual(got["fam"], "C5")
        self.assertEqual(got["mt"], [["accumulation joint state", True, False], ["oi only upper half", False, True]])
        self.assertEqual(got["money"], ["₹1.02 cr", "₹2.50 L", "−₹9,000", "–"])
        self.assertEqual(got["pcts"], ["60%", "−1.23%", "+4.0 pts", "–"])

    def test_paper_book_watch_list_and_nightly_status(self):
        """Step 29: the paper book, the watch list, the freeze badge and the stale banner."""
        ev = json.loads(json.dumps(EVENING))
        ev["body"]["book"] = {"cash": 600000.0, "positions": [
            {"security_id": "I1", "symbol": "AAA", "shares": 10, "value": 100000.0, "lane": "A", "gain": 0.05},
            {"security_id": "I2", "symbol": "BBB", "shares": 5, "value": 300000.0, "lane": "B", "gain": -0.01}]}
        ev["body"]["watch"] = [{"security_id": "I7", "symbol": "LLL", "state": "L+R-", "h20_percentile": 95.0},
                               "not a row"]
        ev["body"]["freeze"] = {"status": "frozen", "sha256": "y"}
        ev["body"]["paper"] = {"era": 1, "first_session": "2026-12-01", "evenings": 9, "restated": ["2026-12-03"]}
        late = json.loads(json.dumps(ev))
        late["body"]["freeze"] = {"status": "not frozen: run after 23:59 IST on the session's day"}
        failed = {"stale": True, "nightly": {"status": "failed", "session": "2026-12-12", "message": "ValueError: x",
                                             "over_budget": False, "restated": []}}
        fine = {"stale": False, "nightly": {"status": "ok", "session": "2026-12-11", "over_budget": True,
                                            "seconds": 71.2}}
        script = r"""
const M = await import(process.argv[2]);
const [ev, late, failed, fine] = JSON.parse(process.argv[3]);
const hold = M.holdings(ev);
console.log(JSON.stringify({
  order: hold.rows.map((r) => r.symbol), weight: hold.rows[0].weight, share: hold.share, cash: hold.cash,
  watch: M.watch(ev).map((w) => [w.symbol, w.label]),
  frozen: [M.headline(ev, '2026-12-12').frozen, M.headline(late, '2026-12-12').frozen],
  paper: M.headline(ev, '2026-12-12').paper,
  failed: M.nightly(failed), fine: M.nightly(fine), none: M.nightly(null),
}));
"""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "check.mjs"
            path.write_text(script)
            res = subprocess.run([NODE, str(path), (STATIC / "js/signals_model.js").as_uri(),
                                  json.dumps([ev, late, failed, fine])], capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        got = json.loads(res.stdout)
        self.assertEqual(got["order"], ["BBB", "AAA"])                       # largest holding first
        self.assertAlmostEqual(got["weight"], 0.3)
        self.assertAlmostEqual(got["share"], 0.4)
        self.assertEqual(got["watch"], [["LLL", "Leader without resilience"]])  # non-rows dropped
        self.assertEqual(got["frozen"], [True, False])
        self.assertEqual(got["paper"]["restated"], ["2026-12-03"])
        self.assertTrue(got["failed"]["stale"] and got["failed"]["failed"])
        self.assertIn("failed", got["failed"]["text"])
        self.assertIsNone(got["fine"]["text"])
        self.assertTrue(got["fine"]["overBudget"])
        self.assertFalse(got["none"]["known"])


class Registration(unittest.TestCase):
    def test_tab_is_registered_and_served(self):
        core = (STATIC / "js/core.js").read_text()
        self.assertRegex(core, r"export const TABS = \[[^\]]*'signals'")
        self.assertIn("signals: 'Signals'", core)
        self.assertRegex(core, r"OWN_DATA_TABS = \[[^\]]*'signals'")
        app = (STATIC / "js/app.js").read_text()
        self.assertIn("import { renderSignals } from './signals.js';", app)
        self.assertIn("signals: renderSignals", app)
        index = (STATIC / "index.html").read_text()
        self.assertIn('/static/js/signals.js', index)
        self.assertIn('/static/signals.css', index)

    def test_tab_reads_only_the_signals_routes(self):
        src = (STATIC / "js/signals.js").read_text()
        paths = set(re.findall(r"['`](/api/[^'`?$]*)", src))
        self.assertTrue(paths)
        self.assertTrue(all(p.startswith("/api/signals/") for p in paths), paths)
        self.assertNotIn("method: 'POST'", src)

    @unittest.skipIf(NODE is None, "node is not installed")
    def test_scripts_parse(self):
        for name in ("signals.js", "signals_model.js", "app.js", "core.js"):
            res = subprocess.run([NODE, "--check", str(STATIC / "js" / name)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
