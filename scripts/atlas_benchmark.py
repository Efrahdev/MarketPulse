"""Forward Atlas latency on a running local preview (reads only; HTTP GETs to 127.0.0.1).

Times the map and status routes against an existing route as the baseline, each cold (first request) and warm
(the next N), and reports p50, p95, max and bytes. The map route only reads published bytes, so its warm time
should be close to the status route's; a much slower map route is a release blocker. Publication cost (archive
prefix, join, kernels, payload) is measured by scripts/atlas_warmstart_check.py on a database copy.

  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_benchmark.py --n 50
Exit 0, or 1 when the map route's warm p95 exceeds --max-ms (default 50 ms).
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.error
import urllib.request

ROUTES = ("/api/version", "/api/rotation/atlas/status", "/api/rotation/atlas", "/api/rotation/overview")


def fetch(url):
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            body, code = r.read(), r.status
    except urllib.error.HTTPError as e:
        body, code = e.read(), e.code
    return (time.perf_counter() - t) * 1000, code, len(body)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8766")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--max-ms", type=float, default=50.0)
    args = ap.parse_args()
    rows = {}
    for route in ROUTES:
        cold, code, size = fetch(args.base + route)
        warm = sorted(fetch(args.base + route)[0] for _ in range(args.n))
        rows[route] = {"code": code, "bytes": size, "cold_ms": round(cold, 1),
                       "p50_ms": round(statistics.median(warm), 1),
                       "p95_ms": round(warm[max(0, int(0.95 * len(warm)) - 1)], 1), "max_ms": round(warm[-1], 1)}
        print(json.dumps({"route": route, **rows[route]}), flush=True)
    m = rows["/api/rotation/atlas"]
    if m["code"] == 200 and m["p95_ms"] > args.max_ms:
        print(f"FAIL: map route warm p95 {m['p95_ms']} ms is over {args.max_ms} ms")
        return 1
    print("map route not served (status explains why)" if m["code"] != 200 else "PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
