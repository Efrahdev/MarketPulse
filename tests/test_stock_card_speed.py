"""The stock card's own reads (15 Dec 2026).

Opening a stock card asks /api/daily, /api/oic and /api/oic_daily for one stock (and /api/card when the stock has no
observation). Before, those replies shared the one "dashboard" slot with today's market-wide board, so they queued behind
its builds, and /api/daily, /api/oic and /api/card each built the same one-stock DashboardData (100 sessions of that
stock's minutes) on their own. Now they have their own lane, and the one-stock build is shared, keyed by exactly what a
kept reply is keyed by, so nothing is served staler than before."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Event
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse.web import shared_reads
from market_pulse.web.shared_reads import STOCK_LANE_SLOTS, SharedBuilds, SharedReads


class SharedBuildTests(TestCase):
    def test_built_once_while_several_requests_ask_together(self):
        builds = SharedBuilds()
        started, release = Event(), Event()
        calls = []

        def build():
            calls.append(1)
            started.set()
            self.assertTrue(release.wait(5))
            return {"built": True}

        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(builds.get, ("SBIN", "v1"), build) for _ in range(4)]
            self.assertTrue(started.wait(5))
            release.set()
            values = [job.result(5) for job in jobs]
        self.assertEqual(calls, [1])
        self.assertTrue(all(value is values[0] for value in values))
        self.assertIs(builds.get(("SBIN", "v1"), lambda: self.fail("kept, not built again")), values[0])

    def test_new_inputs_build_again_and_old_ones_are_dropped(self):
        builds = SharedBuilds(max_entries=2)
        first = builds.get(("SBIN", "v1"), lambda: ["v1"])
        self.assertEqual(builds.get(("SBIN", "v2"), lambda: ["v2"]), ["v2"])
        builds.get(("INFY", "v2"), lambda: ["infy"])
        self.assertIsNot(builds.get(("SBIN", "v1"), lambda: ["v1 again"]), first)  # the oldest was dropped

    def test_a_failed_build_is_not_kept_and_invalidation_clears(self):
        builds = SharedBuilds()
        with self.assertRaises(ValueError):
            builds.get("k", lambda: int("bad"))
        self.assertEqual(builds.get("k", lambda: 1), 1)
        builds.invalidate()
        self.assertEqual(builds.get("k", lambda: 2), 2)

    def test_a_request_waiting_on_the_shared_build_does_not_count_as_foreground(self):
        """Admission (admission.py): a request blocked on another's build must not hold back background work."""
        from time import monotonic, sleep
        from market_pulse.admission import ADMISSION

        builds = SharedBuilds()
        started, release = Event(), Event()

        def build():
            started.set()
            self.assertTrue(release.wait(5))
            return "built"

        def ask():
            with ADMISSION.request():
                return builds.get("k", build)

        shared = Event()
        real_note = shared_reads.note
        before = ADMISSION.state()["active"]["foreground"]
        with patch.object(shared_reads, "note", lambda what, how: (how == "shared" and shared.set(), real_note(what, how))), \
                ThreadPoolExecutor(2) as pool:
            owner = pool.submit(ask)
            self.assertTrue(started.wait(5))
            waiter = pool.submit(ask)
            self.assertTrue(shared.wait(5))  # the second request found the build under way
            deadline = monotonic() + 5
            while ADMISSION.state()["active"]["foreground"] != before + 1 and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(ADMISSION.state()["active"]["foreground"], before + 1)  # only the building request
            release.set()
            self.assertEqual((owner.result(5), waiter.result(5)), ("built", "built"))
        self.assertEqual(ADMISSION.state()["active"]["foreground"], before)

    def test_a_build_overtaken_by_invalidation_is_not_kept(self):
        builds = SharedBuilds()

        def superseded():
            builds.invalidate()
            return "old"

        self.assertEqual(builds.get("k", superseded), "old")
        self.assertEqual(builds.get("k", lambda: "new"), "new")

    def test_the_stock_lane_is_its_own(self):
        reads = SharedReads()
        self.assertGreaterEqual(STOCK_LANE_SLOTS, 2)
        self.assertTrue(reads.slots["dashboard"].acquire(timeout=1))  # today's board is being built
        try:
            self.assertEqual(reads.get("SBIN daily", "stock", 15, lambda: b"daily"), b"daily")
        finally:
            reads.slots["dashboard"].release()


try:
    import duckdb  # noqa: F401  (the server tests need the real database engine)
except ImportError:  # pragma: no cover - CI installs requirements.txt
    duckdb = None

if duckdb is not None:
    import json

    from market_pulse.web import server as web_server
    import test_day_store as day_store_tests  # a module name, so its own tests are not collected here again
    from test_phase3 import TODAY, at

    class StockCardServer(day_store_tests.DayStoreServer):
        def stock(self, path, sym="SBIN", day=TODAY):
            return self.get(f"{path}?sym={sym}&date={day}")

        def one_stock_builds(self, calls, sym="SBIN"):
            return sum(1 for args, kwargs in calls if kwargs.get("symbols") == [sym])

        def counting(self):
            calls, real = [], web_server.DashboardData

            def build(*args, **kwargs):
                calls.append((args, kwargs))
                return real(*args, **kwargs)

            return calls, patch.object(web_server, "DashboardData", side_effect=build)

        def test_daily_oic_and_card_share_one_build_with_the_same_replies(self):
            calls, counted = self.counting()
            with counted:
                shared = {path: self.stock(path)[0] for path in ("/api/daily", "/api/oic", "/api/card")}
            self.assertEqual(self.one_stock_builds(calls), 1)
            # The same replies as three separate builds (the code before 15 Dec 2026).
            self.server.reads.invalidate()
            self.server.stock_builds.get = lambda key, build: build()
            calls, counted = self.counting()
            with counted:
                separate = {path: self.stock(path)[0] for path in ("/api/daily", "/api/oic", "/api/card")}
            self.assertEqual(self.one_stock_builds(calls), 3)
            self.assertEqual(shared, separate)
            self.assertTrue(json.loads(shared["/api/daily"])["days"])

        def test_new_minutes_build_the_stock_again(self):
            self.stock("/api/oic")
            calls, counted = self.counting()
            self.minutes_today(140, bump=3.0)  # the next refresh steps close with new prices
            self.now = at(TODAY, 11, 40)
            with counted:
                self.stock("/api/oic")
                self.stock("/api/daily")
            self.assertEqual(self.one_stock_builds(calls), 1)  # built again for the new version, then shared

        def test_an_earlier_day_and_another_stock_are_built_on_their_own(self):
            calls, counted = self.counting()
            with counted:
                self.stock("/api/daily")
                self.stock("/api/daily", sym="INFY")
                self.stock("/api/daily", day=self.days[-3])
            self.assertEqual(self.one_stock_builds(calls), 2)
            self.assertEqual(self.one_stock_builds(calls, "INFY"), 1)

        def test_a_stock_card_does_not_wait_behind_todays_board(self):
            slot = self.server.reads.slots["dashboard"]
            self.assertTrue(slot.acquire(timeout=1))  # today's board is being built
            try:
                for path in ("/api/daily", "/api/oic", "/api/oic_daily", "/api/card"):
                    body, how = self.stock(path)
                    self.assertEqual(how, "built", path)
            finally:
                slot.release()
            self.assertIn("days", json.loads(self.stock("/api/daily")[0]))

        def test_the_board_itself_still_uses_its_own_lane(self):
            slot = self.server.reads.slots["stock"]
            held = [slot.acquire(timeout=1) for _ in range(STOCK_LANE_SLOTS)]
            try:
                self.assertTrue(all(held))
                body, how = self.get(f"/api/day?dataset=live&date={TODAY}")
                self.assertEqual(how, "built")
            finally:
                for _ in held:
                    slot.release()
            self.assertEqual(json.loads(body)["date"], TODAY.isoformat())


class TimingScriptTests(TestCase):
    """scripts/stock_card_timing.py: each open is measured from its click, split per read, and summed up as p50/p95."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import stock_card_timing
        self.timing = stock_card_timing

    def probe(self, usable=1900.0, full=2500.0):
        read = lambda start, end, total: {"start": start, "request_start": start + 10, "first_byte": end - 1, "end": end,  # noqa: E731
                                         "server": {"wait": 300.0, "sql": 200.0, "py": 100.0, "json": 5.0, "total": total}}
        boot = [{"name": "/api/meta", "start": 1050.0, "request_start": 1080.0, "first_byte": 1100.0, "end": 1110.0,
                 "server": {"total": 5.0}},
                {"name": "/api/day?dataset=live&date=2026-12-15&overview=1", "start": 1110.0, "request_start": 1111.0,
                 "first_byte": 1390.0, "end": 1395.0, "server": {"wait": 200.0, "total": 260.0}}]
        return {"sym": "TECHM", "overview": True, "painted": 1400.0, "usable": usable, "full": full, "group": 2600.0, "res": boot,
                "reads": {"oic": read(1200.0, 1800.0, 550.0), "oic_daily": read(1210.0, 1500.0, 250.0),
                          "daily": read(1220.0, 1850.0, 600.0), "intel": read(1230.0, 1300.0, 50.0)}}

    def test_a_sample_is_split_from_the_click(self):
        s = self.timing.sample("x", "candidate", "first", "rs-row", self.probe(), click=1000.0)
        self.assertTrue(s["ok"])
        self.assertEqual((s["painted"], s["usable"], s["full"]), (400.0, 900.0, 1500.0))
        self.assertEqual(s["first_read_start"], 200.0)
        self.assertEqual(s["render_tail"], 50.0)  # usable 1900 after the last read at 1850
        self.assertEqual(s["daily.request"], 630.0)
        self.assertEqual(s["daily.network"], 30.0)  # 630 seen by the browser, 600 in the server
        self.assertEqual(s["daily.sql"], 200.0)
        self.assertEqual(s["headers"], 849.0)  # the last response headers: daily's, at 1849
        self.assertEqual(s["last_read"], "daily")
        self.assertEqual((s["daily.issued"], s["daily.queued"]), (220.0, 10.0))
        self.assertEqual(s["group"], 1600.0)
        self.assertEqual((s["boot.meta.issued"], s["boot.meta.queued"], s["boot.meta.request"]), (50.0, 30.0, 60.0))
        self.assertEqual((s["boot.day.issued"], s["boot.day.wait"]), (110.0, 200.0))

    def test_a_card_that_never_became_usable_is_kept_as_failed(self):
        state = {"card": True, "missing": ["intel"], "waiting_on": [".sc2-intel-body"], "errors": []}
        s = self.timing.sample("x", "baseline", "first", "link", self.probe(usable=None), click=1000.0,
                               reason="usable not reached in 90000 ms (TimeoutError)", state=state)
        self.assertFalse(s["ok"])
        self.assertEqual(s["reason"], "usable not reached in 90000 ms (TimeoutError)")
        self.assertEqual(s["state"]["missing"], ["intel"])
        self.assertEqual(s["painted"], 400.0)
        self.assertEqual(self.timing.sample("x", "baseline", "first", "link", None, 1000.0)["reason"], "no probe on the page")
        rows = self.timing.summarise([s, self.timing.sample("x", "baseline", "first", "link", self.probe(), 1000.0)])
        self.assertEqual((rows[0]["n"], rows[0]["failed"], rows[0]["usable"]["n"]), (2, 1, 1))

    def test_percentiles_are_nearest_rank_with_their_counts(self):
        samples = [self.timing.sample("x", "candidate", "repeat", "link", self.probe(usable=1000.0 + ms, full=None), 1000.0)
                   for ms in range(100, 2100, 100)]  # 20 samples, usable 100..2000 ms
        row = self.timing.summarise(samples)[0]
        self.assertEqual(row["usable"], {"n": 20, "p50": 1000.0, "p95": 1900.0})
        self.assertEqual(row["full"]["n"], 0)

    def test_an_open_that_raises_is_a_failed_sample_with_its_reason(self):
        class Context:
            def __init__(self):
                self.hooks = []

            def on(self, event, hook):
                self.hooks.append(hook)

            def remove_listener(self, event, hook):
                self.hooks.remove(hook)

            def new_page(self):
                raise RuntimeError("Target page, context or browser has been closed")

        context = Context()
        s = self.timing.measure(context, "x", "candidate", "first", "link", "live|2026-12-15", "TECHM", 1000)
        self.assertEqual((s["ok"], s["sym"]), (False, "TECHM"))
        self.assertEqual(s["reason"], "RuntimeError: Target page, context or browser has been closed")
        self.assertEqual(context.hooks, [])  # the listener is removed again

    def fake(self, answers):
        """A context and page whose evaluate answers from `answers` (expression -> value, callable or exception)."""
        test = self

        class Page:
            closed = False

            def on(self, event, hook):
                pass

            def goto(self, url, wait_until=None):
                pass

            def wait_for_timeout(self, ms):
                pass

            def wait_for_function(self, *args, **kwargs):
                test.fail("wait_for_function needs eval, which the dashboard's CSP refuses")

            def evaluate(self, expression):
                for key, value in answers.items():
                    if key in expression:
                        if isinstance(value, BaseException):
                            raise value
                        return value() if callable(value) else value
                return None

            def close(self):
                self.closed = True

        class Context:
            def __init__(self):
                self.page = Page()

            def on(self, event, hook):
                hook(self.page)

            def remove_listener(self, event, hook):
                pass

            def new_page(self):
                return self.page

        return Context()

    def test_waiting_polls_with_evaluate_not_an_eval_in_the_page(self):
        polls = iter([False, False, True])
        probe = self.probe()
        context = self.fake({"usable != null": lambda: next(polls), "full != null": True, "performance.timeOrigin": 1000.0,
                             "__cardProbe ||": probe})
        s = self.timing.measure(context, "x", "candidate", "first", "link", "live|2026-12-14", "TECHM", 5000)
        self.assertTrue(s["ok"], s)
        self.assertEqual(s["usable"], 900.0)  # from the probe's own clock, not the poll
        self.assertTrue(context.page.closed)

    def test_an_error_while_waiting_is_kept_as_it_was_raised(self):
        class Error(Exception):
            pass

        csp = Error("EvalError: Refused to evaluate a string as JavaScript because 'unsafe-eval' is not allowed")
        context = self.fake({"usable != null": csp, "performance.timeOrigin": 1000.0, "__cardProbe ||": None})
        s = self.timing.measure(context, "x", "baseline", "first", "link", "live|2026-12-14", "TECHM", 5000)
        self.assertFalse(s["ok"])
        self.assertEqual(s["reason"], "Error: EvalError: Refused to evaluate a string as JavaScript because 'unsafe-eval' is not allowed")

    def test_a_real_timeout_says_so(self):
        context = self.fake({"usable != null": False, "performance.timeOrigin": 1000.0, "__cardProbe ||": None})
        s = self.timing.measure(context, "x", "baseline", "first", "link", "live|2026-12-14", "TECHM", 0)
        self.assertEqual(s["reason"], "usable not reached in 0 ms")

    def test_the_slowest_opens_name_the_read_that_came_last(self):
        rows = self.timing.slowest([self.timing.sample("x", "candidate", "first", "link", self.probe(usable=1000.0 + ms), 1000.0)
                                    for ms in (900.0, 2900.0, 1900.0)], count=2)
        self.assertEqual([r["usable"] for r in rows], [2900.0, 1900.0])
        self.assertEqual((rows[0]["last_read"], rows[0]["last.sql"], rows[0]["last.queued"]), ("daily", 200.0, 10.0))

    def test_the_console_report_names_each_failure_and_the_slowest_opens(self):
        import contextlib
        import io
        good = self.timing.sample("x", "candidate", "first", "link", self.probe(), 1000.0)
        bad = self.timing.sample("x", "baseline", "first", "link", self.probe(usable=None), 1000.0,
                                 reason="usable not reached in 90000 ms (TimeoutError)",
                                 state={"card": True, "missing": ["intel"], "waiting_on": [], "errors": [{"kind": "http", "text": "503 /api/x"}]})
        bad["browser"] = ["console: boom"]
        samples = [good, bad]
        receipt = {"samples": samples, "summary": self.timing.summarise(samples), "slowest": self.timing.slowest(samples)}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.timing.report(receipt)
        text = out.getvalue()
        self.assertIn("usable not reached in 90000 ms (TimeoutError) | card True, missing ['intel']", text)
        self.assertIn("console: boom", text)
        self.assertIn("http: 503 /api/x", text)
        self.assertIn("last daily: issued 220.0; queued 10.0", text)
        self.assertIn("before the paint: meta.issued 50.0", text)

    def test_the_day_and_stocks_can_be_pinned(self):
        meta = {"days": [{"dataset": "live", "date": "2026-12-15"}, {"dataset": "live", "date": "2026-12-14"},
                         {"dataset": "demo", "date": "2026-11-26"}]}
        with patch.object(self.timing, "get_json", lambda url: meta if url.endswith("/api/meta") else []):
            self.assertEqual(self.timing.plan("x", "TECHM", "2026-12-14", ["HDFCBANK", "TECHM"]),
                             ("live|2026-12-14", ["HDFCBANK", "TECHM"]))
            self.assertEqual(self.timing.plan("x", "TECHM")[0], "live|2026-12-15")
            with self.assertRaises(SystemExit):
                self.timing.plan("x", "TECHM", "2026-12-01")

    def test_the_page_load_before_meta_is_split_out(self):
        probe = self.probe()
        probe["assets"] = [{"name": "/static/js/app.js", "start": 1001.0, "end": 1020.0},
                           {"name": "/static/js/stocks.js", "start": 1021.0, "end": 1045.0},
                           {"name": "/static/js/late.js", "start": 1300.0, "end": 1310.0}]  # after meta: not counted
        s = self.timing.sample("x", "candidate", "repeat", "link", probe, 1000.0)
        self.assertEqual((s["boot.page.files"], s["boot.page.loaded"]), (2, 45.0))
        self.assertEqual(s["boot.day.total"], 260.0)

    def test_the_server_log_keeps_only_this_opens_replies(self):
        now = 2_000_000.0
        items = {"request": [{"t": now - 50, "n": "/api/day", "ms": 9.0},
                             {"t": now - 1, "n": "/api/daily", "ms": 40.0, "x": {"cache": "built", "stock_data": "kept"},
                              "st": {"sql": 12.0, "send": 0.2}},
                             {"t": now - 0.5, "n": "/api/perf", "ms": 1.0}],
                 "admission": [{"t": now - 1, "n": "history", "ms": 300.0}, {"t": now - 0.9, "n": "history", "ms": 200.0}]}
        asked = []

        def get_json(url):
            asked.append(url)
            return {"items": items["request" if "raw=request" in url else "admission"]}

        with patch.object(self.timing, "get_json", get_json), patch.object(self.timing.time, "time", lambda: now):
            view = self.timing.server_view("http://127.0.0.1:8768", (now - 2) * 1000)
        self.assertEqual(view["request"], [{"n": "/api/daily", "ms": 40.0, "cache": "built", "stock_data": "kept",
                                            "st": {"sql": 12.0}}])
        self.assertEqual(view["admission"], {"history": {"n": 2, "ms": 500.0}})
        self.assertTrue(all("since=3.0" in url for url in asked))

    def test_the_live_ports_are_refused(self):
        with self.assertRaises(SystemExit):
            self.timing.refuse_production("http://127.0.0.1:8766", False)
        self.timing.refuse_production("http://127.0.0.1:8768", False)
