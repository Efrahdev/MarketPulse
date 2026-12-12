"""Step 26: read-only signals API. Replies come from published files only; an evening is written once and every
read rehashes it."""
import datetime as dt
import http.client
import json
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook import api as A  # noqa: E402

D1, D2 = dt.date(2026, 12, 10), dt.date(2026, 12, 11)


def body(session, extra=0.0):
    return {"session": session, "engine": "rulebook-v3.0:test",
            "decision": {"equity": 1_000_000.0 + extra, "allowed_exposure": 0.6, "binding": "crash"},
            "orders": [{"side": "buy", "security_id": "INE1", "symbol": "AAA", "shares": 10, "rank": 1}],
            "ranked": [{"rank": 1, "security_id": "INE1", "symbol": "AAA", "lane": "A", "h40_score": 0.41},
                       {"rank": 2, "security_id": "INE2", "symbol": "BBB", "lane": "B", "h40_score": 0.20}],
            "watch": [], "skipped": [], "notes": []}


class Publish(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.store = A.Store(self.root)

    def get(self, path, **args):
        code, raw = A.handle(path, {k: [v] for k, v in args.items()}, self.store, dt.date(2026, 12, 12))
        return code, json.loads(raw)

    def test_nothing_published(self):
        self.assertEqual(self.get("/api/signals/latest")[0], 404)
        code, st = self.get("/api/signals/status")
        self.assertEqual((code, st["published"], st["latest"]), (200, 0, None))
        self.assertEqual(self.get("/api/signals/challengers")[0], 404)

    def test_publish_once(self):
        A.publish(self.root, D1, body(D1))
        A.publish(self.root, D1, body(D1))                      # the same evening again is a no-op
        with self.assertRaises(A.AlreadyPublished):
            A.publish(self.root, D1, body(D1, extra=1.0))
        with self.assertRaises(ValueError):
            A.publish(self.root, D2, {**body(D2), "x": float("nan")})
        self.assertFalse((self.root / "signals" / f"{D2}.json").exists())

    def test_latest_evening_and_list(self):
        A.publish(self.root, D1, body(D1))
        A.publish(self.root, D2, body(D2, extra=5.0))
        code, rec = self.get("/api/signals/latest")
        self.assertEqual((code, rec["session"], rec["verified"]), (200, D2.isoformat(), True))
        self.assertEqual(rec["body"]["decision"]["equity"], 1_000_005.0)
        self.assertEqual(self.get("/api/signals/evenings")[1]["sessions"], [D2.isoformat(), D1.isoformat()])
        self.assertEqual(self.get("/api/signals/evening", date=D1.isoformat())[1]["session"], D1.isoformat())
        self.assertEqual(self.get("/api/signals/evening", date="2026-12-01")[0], 404)
        self.assertEqual(self.get("/api/signals/evening", date="11-12-2026")[0], 400)
        self.assertEqual(self.get("/api/signals/evening")[0], 400)
        code, st = self.get("/api/signals/status")
        self.assertEqual((st["published"], st["latest"], st["days_old"], st["latest_verified"]),
                         (2, D2.isoformat(), 1, True))
        self.assertEqual(self.get("/api/signals/nope")[0], 404)

    def test_edited_file_is_unverified(self):
        path = A.publish(self.root, D1, body(D1))
        rec = json.loads(path.read_text())
        rec["body"]["orders"][0]["shares"] = 1000
        path.write_text(json.dumps(rec))
        code, got = self.get("/api/signals/latest")
        self.assertEqual(code, 200)
        self.assertFalse(got["verified"])

    def test_stock_history(self):
        A.publish(self.root, D1, body(D1))
        b = body(D2)
        b["ranked"] = b["ranked"][1:]
        b["orders"] = []
        A.publish(self.root, D2, b)
        code, got = self.get("/api/signals/stock", id="INE1")
        self.assertEqual([e["session"] for e in got["evenings"]], [D1.isoformat()])
        self.assertEqual(got["evenings"][0]["orders"][0]["shares"], 10)
        self.assertEqual(len(self.get("/api/signals/stock", id="INE2")[1]["evenings"]), 2)
        self.assertEqual(self.get("/api/signals/stock")[0], 400)

    def test_reports_are_strict_json(self):
        for kind, name in (("challengers", "challengers_2026-12-10.json"), ("challengers", "challengers_2026-12-11.json"),
                           ("matched", "matched_2026-12-11.json")):
            (self.root / kind).mkdir(exist_ok=True)
            (self.root / kind / name).write_text(json.dumps({"file": name, "x": float("nan")}))
        code, got = self.get("/api/signals/challengers")
        self.assertEqual((code, got["file"]), (200, "challengers_2026-12-11.json"))
        self.assertIsNone(got["report"]["x"])
        self.assertEqual(self.get("/api/signals/matched")[0], 200)
        self.assertEqual(self.get("/api/signals/status")[1]["reports"]["matched"], "matched_2026-12-11.json")

    def test_reads_are_cached_until_the_file_changes(self):
        A.publish(self.root, D1, body(D1))
        a = self.store.evening(D1)
        self.assertIs(self.store._read(self.root / "signals" / f"{D1}.json"),
                      self.store._read(self.root / "signals" / f"{D1}.json"))
        self.assertTrue(a["verified"])


class ThroughTheServer(unittest.TestCase):
    """The route is answered by the dashboard server from the store, before any database read."""

    def test_status_over_http(self):
        try:
            from test_phase3 import Fixture
        except Exception as exc:                                   # pragma: no cover - optional heavy fixture
            self.skipTest(f"server fixture unavailable: {exc}")
        from market_pulse.web import server as SV

        class Case(Fixture):
            def runTest(self_inner):
                pass
        case = Case()
        case.setUp()
        self.addCleanup(case.doCleanups)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        A.publish(Path(tmp.name), D1, body(D1))
        saved = list(SV._SIGNALS_STORE)
        SV._SIGNALS_STORE[:] = [A.Store(Path(tmp.name))]
        self.addCleanup(lambda: SV._SIGNALS_STORE.__setitem__(slice(None), saved))
        srv = SV.serve(case.db, 0)
        srv.prebuild.stop()
        Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        con = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        self.addCleanup(con.close)
        con.request("GET", "/api/signals/latest")
        reply = con.getresponse()
        got = json.loads(reply.read())
        self.assertEqual((reply.status, got["session"], got["verified"]), (200, D1.isoformat(), True))


if __name__ == "__main__":
    unittest.main()
