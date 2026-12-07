"""Repeatable latency baseline against the running Market Pulse (read-only GET requests).

Run while the session is live, from the project root:
    .venv\\Scripts\\python.exe -I scripts\\perf_baseline.py            (about 4 minutes)
    .venv\\Scripts\\python.exe -I scripts\\perf_baseline.py --quick    (about 1 minute)

It sends requests one at a time, as a person clicking would, so it adds little load. For every
request it keeps the end-to-end time seen by the client and the server's own stage split
(Server-Timing: wait, lock, sql, json, py). At the end it adds the server's background
records for the same minutes (collector flushes, history passes, chart builds, scheduler lag)
and writes runtime/performance/baseline_<time>.json and .md.

Numbers are only as good as the sample: the report prints the count beside every percentile.
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))


def percentile(values, share):
    values = sorted(values)
    if not values:
        return None
    return values[max(0, min(len(values) - 1, -int(-share * len(values) // 1) - 1))]


class Probe:
    def __init__(self, base):
        self.base = base
        self.samples = defaultdict(list)

    def get(self, label, path, timeout=90):
        started = time.perf_counter()
        status, size, stages, body = 0, 0, {}, b""
        try:
            with urlopen(self.base + path, timeout=timeout) as response:
                body = response.read()
                status, size = response.status, len(body)
                stages = parse_timing(response.headers.get("Server-Timing"))
        except HTTPError as exc:
            status = exc.code
            stages = parse_timing(exc.headers.get("Server-Timing"))
        except (URLError, OSError) as exc:
            status = type(exc).__name__
        ms = (time.perf_counter() - started) * 1000
        self.samples[label].append({"ms": round(ms, 2), "status": status, "bytes": size, "stages": stages})
        return body

    def json(self, label, path):
        body = self.get(label, path)
        try:
            return json.loads(body) if body else None
        except ValueError:
            return None


def parse_timing(header):
    stages = {}
    for part in (header or "").split(","):
        name, _, rest = part.strip().partition(";dur=")
        if rest:
            try:
                stages[name] = float(rest)
            except ValueError:
                pass
    return stages


def summarise(samples):
    rows = []
    for label, items in samples.items():
        times = [item["ms"] for item in items]
        errors = sum(1 for item in items if item["status"] != 200)
        stage_names = sorted({name for item in items for name in item["stages"]})
        rows.append({
            "label": label, "count": len(items), "errors": errors,
            "p50": percentile(times, .5), "p95": percentile(times, .95), "p99": percentile(times, .99),
            "max": max(times), "kb_median": round(percentile([i["bytes"] for i in items], .5) / 1024, 1),
            "stage_p95": {name: percentile([i["stages"].get(name, 0.0) for i in items], .95) for name in stage_names},
        })
    return rows


def run(base, quick):
    probe = Probe(base)
    started = time.time()
    build = probe.json("build", "/api/build") or {}
    watch = probe.json("watchlist", "/api/watchlist") or []
    stocks = [row["instrument"] for row in watch if row.get("instrument") and not row.get("benchmark")]
    indices = [row["instrument"] for row in watch if row.get("instrument") and row.get("benchmark")]
    futures = [leg["id"] for row in watch for leg in row.get("instruments", []) if leg.get("expiry")][:5]
    picks = (indices[:2] + stocks[: (6 if quick else 20)] + futures[: (1 if quick else 5)])

    # 1. First open of each instrument (warm if start-up warming already reached it).
    for instrument in picks:
        probe.get("bars first open 3m", f"/api/bars?instrument={quote(instrument)}&interval=3")
    # 2. Switching back and forth between instruments and timeframes, as a user does.
    for round_ in range(2 if quick else 5):
        for instrument in picks[:6]:
            for interval in (3, 15):
                probe.get(f"bars switch {interval}m", f"/api/bars?instrument={quote(instrument)}&interval={interval}")
    # 3. Live polling of one chart once a second, exactly like the page (only changed bars).
    target = picks[2] if len(picks) > 2 else (picks[0] if picks else None)
    if target:
        reply = probe.json("bars first open 3m", f"/api/bars?instrument={quote(target)}&interval=3") or {}
        version, revision = reply.get("version"), reply.get("revision")
        for _ in range(20 if quick else 90):
            time.sleep(1)
            data = probe.json("bars live poll", f"/api/bars?instrument={quote(target)}&interval=3"
                                                f"&version={version}&revision={revision}") or {}
            version = data.get("version", version)
            revision = data.get("revision", revision)
    # 4. Dashboard reads, as the pages make them.
    today = datetime.now(IST).date().isoformat()
    for _ in range(10 if quick else 30):
        probe.get("dashboard version", "/api/version")
    for _ in range(2 if quick else 5):
        probe.get("dashboard meta", "/api/meta")
    version = (probe.json("dashboard version", "/api/version") or {}).get("version", "")
    revision = quote(str(version))
    probe.get("dashboard day overview", f"/api/day?dataset=live&date={today}&overview=1&revision={revision}")
    probe.get("dashboard day full", f"/api/day?dataset=live&date={today}&revision={revision}")
    probe.get("dashboard day full (repeat)", f"/api/day?dataset=live&date={today}&revision={revision}")
    probe.get("dashboard scan", f"/api/scan?date={today}&revision={revision}")
    probe.get("dashboard momentum", f"/api/momentum?date={today}")
    probe.get("dashboard market table", f"/api/market?date={today}")
    probe.get("dashboard stock SBIN", "/api/stock?symbol=SBIN")
    probe.get("dashboard daily SBIN", f"/api/daily?sym=SBIN&date={today}")
    if not quick:
        time.sleep(16)  # past the 15 s reply cache: does the same version get rebuilt?
        probe.get("dashboard day full (16 s later, same version)", f"/api/day?dataset=live&date={today}&revision={revision}")
    seconds = time.time() - started + 5
    server = probe.json("perf", f"/api/perf?since={seconds:.0f}") or {}
    return {"base": base, "build": build, "started_ist": datetime.fromtimestamp(started, IST).isoformat(timespec="seconds"),
            "seconds": round(time.time() - started, 1), "quick": quick, "client": summarise(probe.samples),
            "server": server.get("summary", []), "raw": probe.samples}


def fmt(value):
    return "" if value is None else (f"{value:,.0f}" if value >= 100 else f"{value:,.1f}")


def report(result):
    lines = [f"# Latency baseline {result['started_ist']}", "",
             f"Build {result['build'].get('build')} · process {result['build'].get('pid')} · started "
             f"{result['build'].get('started')} · Python {result['build'].get('python')} "
             f"(GIL {'on' if result['build'].get('gil_enabled') else 'off'}) · run {result['seconds']} s", "",
             "## Client view (ms, one request at a time)", "",
             "| Request | n | errors | p50 | p95 | p99 | max | KB | server stage p95 |", "|---|---|---|---|---|---|---|---|---|"]
    for row in result["client"]:
        stages = ", ".join(f"{k} {fmt(v)}" for k, v in row["stage_p95"].items() if k != "total")
        lines.append(f"| {row['label']} | {row['count']} | {row['errors']} | {fmt(row['p50'])} | {fmt(row['p95'])} | "
                     f"{fmt(row['p99'])} | {fmt(row['max'])} | {row['kb_median']} | {stages} |")
    lines += ["", "## Server records for the same minutes (ms)", "",
              "| Kind | Name | n | p50 | p95 | p99 | max | stage p95 |", "|---|---|---|---|---|---|---|---|"]
    for row in result["server"]:
        stages = ", ".join(f"{k} {fmt(v)}" for k, v in (row.get("stage_p95") or {}).items())
        lines.append(f"| {row['kind']} | {row['name']} | {row['count']} | {fmt(row['p50'])} | {fmt(row['p95'])} | "
                     f"{fmt(row['p99'])} | {fmt(row['max'])} | {stages} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    result = run(f"http://127.0.0.1:{args.port}", args.quick)
    folder = ROOT / "runtime" / "performance"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(IST).strftime("%Y%m%d_%H%M")
    (folder / f"baseline_{stamp}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    text = report(result)
    (folder / f"baseline_{stamp}.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"Saved runtime/performance/baseline_{stamp}.md and .json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
