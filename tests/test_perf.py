"""Phase 0: build identity, stage timings and the launcher's build check."""
import json
from pathlib import Path
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse import perf
from market_pulse.web.server import serve
from market_pulse.web.shared_reads import SharedReads
import build_check
from test_chart_bars import CASH, database


class TimingTests(TestCase):
    def tearDown(self):
        perf.end()

    def test_timed_cursor_counts_execute_and_fetch_as_sql(self):
        db = duckdb.connect(":memory:")
        self.addCleanup(db.close)
        timer = perf.begin()
        with perf.TimedCursor(db.cursor()) as conn:
            self.assertEqual(conn.execute("SELECT range FROM range(3)").fetchall(), [(0,), (1,), (2,)])
            self.assertEqual(conn.execute("SELECT ?::INTEGER + 1", [1]).fetchone(), (2,))
        self.assertGreater(timer.stages["sql"], 0)
        header = timer.header()
        self.assertIn("sql;dur=", header)
        self.assertIn("py;dur=", header)
        self.assertIn("total;dur=", header)

    def test_stage_without_a_request_does_nothing(self):
        perf.end()
        with perf.stage("sql"):
            pass
        perf.note("cache", "hit")  # no timer: ignored, no error
        self.assertIsNone(perf.current())

    def test_shared_reads_notes_hit_and_build(self):
        reads = SharedReads()
        timer = perf.begin()
        self.assertEqual(reads.get("k", "dashboard", 60, lambda: b"x"), b"x")
        self.assertEqual(timer.extra["cache"], "built")
        self.assertIn("wait", timer.stages)
        timer = perf.begin()
        reads.get("k", "dashboard", 60, lambda: b"y")
        self.assertEqual(timer.extra["cache"], "hit")

    def test_recorder_summary_percentiles_and_errors(self):
        recorder = perf.Recorder()
        for ms in range(1, 101):
            timer = perf.Timer()
            timer.stages["sql"] = ms / 2000
            timer.start -= ms / 1000
            recorder.request("/api/x", 503 if ms == 100 else 200, 10, timer, 0.0)
        row = next(r for r in recorder.summary() if r["name"] == "/api/x")
        self.assertEqual(row["count"], 100)
        self.assertEqual(row["errors"], 1)
        self.assertAlmostEqual(row["p50"], 50, delta=1)
        self.assertAlmostEqual(row["p95"], 95, delta=1)
        self.assertAlmostEqual(row["p99"], 99, delta=1)
        self.assertAlmostEqual(row["stage_p95"]["sql"], 47.5, delta=1)
        self.assertIn("py", row["stage_p95"])
        self.assertEqual(perf.percentile([], .5), None)
        self.assertEqual(perf.percentile([5], .99), 5)

    def test_build_is_stable_and_changes_with_the_files(self):
        self.assertEqual(perf.source_build(), perf.BUILD)
        self.assertRegex(perf.BUILD, r"^[0-9a-f]{12}$")


class ServerTests(TestCase):
    def setUp(self):
        self.db = database()
        self.server = serve(self.db, 0)
        self.thread = Thread(target=self.server.serve_forever)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.db.close()

    def get(self, path, headers=None):
        return urlopen(Request(self.base + path, headers=headers or {}), timeout=10)

    def test_recorder_does_not_write_files_for_a_test_database(self):
        self.assertIsNone(perf.RECORDER.folder)

    def test_build_endpoint_and_headers(self):
        with self.get("/api/build") as response:
            build = json.loads(response.read())
            self.assertEqual(response.headers["X-Market-Pulse-Build"], perf.BUILD)
        self.assertEqual(build["build"], perf.BUILD)
        self.assertEqual(build["on_disk"], perf.BUILD)
        self.assertEqual(build["api"], perf.API_VERSION)
        self.assertIn("pid", build)
        self.assertIn("gil_enabled", build)
        with self.get("/chart") as response:
            self.assertIn(f'<meta name="mp-build" content="{perf.BUILD}">'.encode(), response.read())
        with self.get("/perf.js") as response:
            etag = response.headers["ETag"]
            self.assertIn(b"X-Market-Pulse-Build", response.read())
        with self.assertRaises(HTTPError) as caught:
            self.get("/perf.js", {"If-None-Match": etag})
        self.assertEqual(caught.exception.code, 304)
        self.assertEqual(caught.exception.headers["X-Market-Pulse-Build"], perf.BUILD)

    def test_bars_reply_carries_stage_timings_and_is_recorded(self):
        with self.get(f"/api/bars?instrument={CASH}&interval=3") as response:
            timing = response.headers["Server-Timing"]
            self.assertTrue(json.loads(response.read())["bars"])
        for stage in ("lock;dur=", "sql;dur=", "py;dur=", "total;dur="):
            self.assertIn(stage, timing)
        with self.get("/api/perf") as response:
            summary = json.loads(response.read())["summary"]
        names = {row["name"] for row in summary if row["kind"] == "request"}
        self.assertIn("/api/bars full", names)
        chart = [row for row in summary if row["kind"] == "chart" and row["name"] == "build"]
        self.assertTrue(chart)
        with self.get("/api/perf?raw=request&limit=5") as response:
            items = json.loads(response.read())["items"]
        bars = [item for item in items if item["n"] == "/api/bars full"][-1]
        self.assertEqual(bars["x"]["status"], 200)
        self.assertIn("send", bars["st"])

    def test_dashboard_reply_counts_sql_and_json(self):
        with self.get("/api/market") as response:
            timing = response.headers["Server-Timing"]
        self.assertIn("sql;dur=", timing)
        self.assertIn("json;dur=", timing)

    def test_client_timings_need_the_local_origin(self):
        body = json.dumps([{"n": "chart-open", "ms": 42.5, "iv": "3", "page": "/chart", "kind": "x", "name": "y"},
                           {"n": "bad", "ms": "x"}]).encode()
        with self.assertRaises(HTTPError) as caught:
            urlopen(Request(self.base + "/api/perf/client", data=body, method="POST"), timeout=5)
        self.assertEqual(caught.exception.code, 403)
        request = Request(self.base + "/api/perf/client", data=body, method="POST",
                          headers={"Origin": self.base, "Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 204)
        items = perf.RECORDER.items("browser")
        self.assertEqual(items[-1]["n"], "chart-open")
        self.assertEqual(items[-1]["ms"], 42.5)
        self.assertEqual(items[-1]["x"]["iv"], "3")
        self.assertEqual(items[-1]["k"], "browser")
        with self.assertRaises(HTTPError) as caught:
            self.get("/api/perf?since=abc")
        self.assertEqual(caught.exception.code, 400)

    def test_build_check_matches_the_running_server(self):
        self.assertEqual(build_check.main(self.server.server_port), 0)
        with patch.object(build_check, "source_build", return_value="000000000000"):
            self.assertEqual(build_check.main(self.server.server_port), 2)


class BuildCheckTests(TestCase):
    def test_nothing_listening_is_not_market_pulse(self):
        self.assertEqual(build_check.main(9), 3)

    def test_a_server_without_build_stamps_is_older(self):
        class Old(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_error(404)

            def log_message(self, *_):
                pass
        old = HTTPServer(("127.0.0.1", 0), Old)
        thread = Thread(target=old.serve_forever)
        thread.start()
        try:
            self.assertEqual(build_check.main(old.server_port), 2)
        finally:
            old.shutdown()
            thread.join()
            old.server_close()


class OnDiskBuildTests(TestCase):
    """/api/build's on_disk: never hashed on the request thread (16 Dec 2026: up to 4 s under cold chart loads)."""

    def setUp(self):
        saved = dict(perf._on_disk)
        self.addCleanup(perf._on_disk.update, saved)

    def test_a_fresh_answer_reads_no_file(self):
        perf._on_disk.update(value="abc", read_at=perf.time.monotonic(), thread=None)
        with patch.object(perf, "source_build", side_effect=AssertionError("hashed on the request thread")):
            value, age = perf.on_disk_build()
        self.assertEqual(value, "abc")
        self.assertLess(age, perf.ON_DISK_TTL)

    def test_a_stale_answer_is_returned_at_once_and_refreshed_in_the_background(self):
        from threading import Event, current_thread
        release, ran_on = Event(), []

        def slow_hash():
            ran_on.append(current_thread().name)
            release.wait(5)
            return "def"
        perf._on_disk.update(value="abc", read_at=perf.time.monotonic() - perf.ON_DISK_TTL - 1, thread=None)
        with patch.object(perf, "source_build", side_effect=slow_hash):
            value, age = perf.on_disk_build()  # answered while the hash is still running
            self.assertEqual(value, "abc")
            self.assertGreater(age, perf.ON_DISK_TTL)
            perf.on_disk_build()  # a second stale call starts no second refresh
            release.set()
            perf._on_disk["thread"].join(5)
        self.assertEqual(ran_on, ["build-on-disk"])
        value, age = perf.on_disk_build()
        self.assertEqual(value, "def")
        self.assertLess(age, perf.ON_DISK_TTL)
