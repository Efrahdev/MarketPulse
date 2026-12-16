"""Where the dashboard's time went on one day: a read-only summary of the app's own timing records.

The running app writes every request and background job to runtime/performance/timings_YYYYMMDD.jsonl (perf.py):
requests with their Server-Timing stages (wait, lock, sql, json, py, send) and, since 16 Dec 2026, the session and
lane each dashboard reply served; chart builds, pre-builds, collector flushes, Kite history passes and slow stores,
admission waits, the browser's own fetch-and-parse times and the process loop lag. This script reads one day's
file (nothing else, never the database) and prints, as Markdown:

  1. each route: count, p50 / p95 / max, kept replies (hit) apart from builds
  2. the stage split of the slow builds, so a slow reply is named sql, py, json or waiting
  3. by hour, the board's builds and what the browser saw
  4. background work: Kite history passes, collector flushes, slow stores, pre-builds, loop lag
  5. the slowest requests, each with the background jobs that overlapped it

    python -I scripts/latency_report.py                      today, during or after the session
    python -I scripts/latency_report.py --day 20261216       an earlier day's file
    python -I scripts/latency_report.py --file <path> --out report.md
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IST = timezone(timedelta(hours=5, minutes=30))
BACKGROUND = ("history", "collector", "prebuild", "chart", "admission")


def pct(values, share):
    values = sorted(values)
    if not values:
        return None
    return values[max(0, min(len(values) - 1, -int(-share * len(values) // 1) - 1))]


def ms(x):
    if x is None:
        return "–"
    return f"{x / 1000:.1f} s" if x >= 1000 else f"{x:.0f} ms"


def clock(t):
    return datetime.fromtimestamp(t, IST).strftime("%H:%M:%S")


def read(path):
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def label(item):
    """A request's route, with the lane and kind of session for dashboard replies (today, past, overview)."""
    x = item.get("x") or {}
    name = item["n"]
    lane = x.get("lane")
    if lane in ("overview", "past"):
        return f"{name} ({lane})"
    return name


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def report(rows, top=12):
    req = [r for r in rows if r["k"] == "request"]
    out = [f"# Dashboard latency, {len(req)} requests", ""]
    if not req:
        return "\n".join(out + ["No request records in this file."])
    first, last = min(r["t"] for r in rows), max(r["t"] for r in rows)
    out += [f"Records from {clock(first)} to {clock(last)} IST.", ""]

    # 1. routes
    groups = defaultdict(list)
    for r in req:
        cache = (r.get("x") or {}).get("cache")
        groups[(label(r), "hit" if cache in ("hit", "disk") else "built" if cache else "")].append(r["ms"])
    out += ["## 1. Routes", ""]
    out += table(["route", "reply", "count", "p50", "p95", "max"],
                 [(k[0], k[1] or "–", len(v), ms(pct(v, .5)), ms(pct(v, .95)), ms(max(v)))
                  for k, v in sorted(groups.items(), key=lambda kv: -max(kv[1]))[:30]])

    # 2. stage split of slow builds
    slow = [r for r in req if r["ms"] >= 1000 and r.get("st")]
    out += ["", "## 2. Where the slow replies spent their time (requests over 1 s)", ""]
    if slow:
        stages = defaultdict(lambda: defaultdict(list))
        for r in slow:
            for k, v in r["st"].items():
                stages[label(r)][k].append(v)
        names = ("wait", "lock", "sql", "json", "py", "send")
        out += table(["route", "count", *(f"{n} p50 / max" for n in names)],
                     [(route, len(by.get("py", [])),
                       *(f"{ms(pct(by[n], .5))} / {ms(max(by[n]))}" if by.get(n) else "–" for n in names))
                      for route, by in sorted(stages.items())])
    else:
        out.append("No request took a second or more.")

    # 3. by hour
    out += ["", "## 3. By hour (IST)", ""]
    hours = defaultdict(lambda: {"built": [], "browser": []})
    for r in req:
        if r["n"] == "/api/day" and (r.get("x") or {}).get("cache") == "built":
            hours[clock(r["t"])[:2]]["built"].append(r["ms"])
    for r in rows:
        if r["k"] == "browser" and r["n"].startswith("api /api/day"):
            hours[clock(r["t"])[:2]]["browser"].append(r["ms"])
    out += table(["hour", "/api/day builds", "build p50 / max", "browser fetches", "browser p50 / max"],
                 [(h, len(v["built"]), f"{ms(pct(v['built'], .5))} / {ms(max(v['built']) if v['built'] else None)}",
                   len(v["browser"]), f"{ms(pct(v['browser'], .5))} / {ms(max(v['browser']) if v['browser'] else None)}")
                  for h, v in sorted(hours.items())])

    # 4. background work
    out += ["", "## 4. Background work", ""]
    bg = defaultdict(list)
    for r in rows:
        if r["k"] in BACKGROUND:
            bg[(r["k"], r["n"])].append(r["ms"])
    lags = [(r.get("x") or {}).get("lag_max") for r in rows if r["k"] == "process" and r["n"] == "sample"]
    lags = [x for x in lags if x is not None]
    rows4 = [(f"{k} {n}", len(v), ms(pct(v, .5)), ms(pct(v, .95)), ms(max(v))) for (k, n), v in sorted(bg.items())]
    if lags:
        rows4.append(("process loop lag (worst per 10 s)", len(lags), ms(pct(lags, .5)), ms(pct(lags, .95)), ms(max(lags))))
    out += table(["job", "count", "p50", "p95", "max"], rows4) if rows4 else ["No background records."]

    # 4b. the database's write-ahead log (storage/db_gate.py watch): it should stay near 0 between checkpoints
    samples = [r.get("x") or {} for r in rows if r["k"] == "process" and r["n"] == "sample"]
    wal = [x["db_wal_mb"] for x in samples if x.get("db_wal_mb") is not None]
    if wal:
        out += ["", "## 4b. Database write log", "",
                f"- write-ahead log: median {pct(wal, .5)} MB, max {max(wal)} MB over {len(wal)} samples",
                f"- longest unread result {max(x.get('db_unread_max_s', 0) for x in samples)} s, longest open "
                f"transaction {max(x.get('db_txn_max_s', 0) for x in samples)} s"]
    for r in rows:
        if r["k"] == "database":
            x = r.get("x") or {}
            out.append(f"- {clock(r['t'])} {r['n']}: " + json.dumps(x, separators=(",", ":"))[:300])

    # 5. slowest requests and what overlapped them
    out += ["", f"## 5. The {top} slowest requests and the background jobs running at the same time", ""]
    spans = [(r["t"] - r["ms"] / 1000, r["t"], r) for r in rows if r["k"] in BACKGROUND and r["ms"] >= 500]
    for r in sorted(req, key=lambda r: -r["ms"])[:top]:
        start, end = r["t"] - r["ms"] / 1000, r["t"]
        x = r.get("x") or {}
        st = ", ".join(f"{k} {ms(v)}" for k, v in (r.get("st") or {}).items() if v >= 100)
        out.append(f"- {clock(start)} {label(r)} {ms(r['ms'])} ({x.get('cache', '–')}, day {x.get('day', '–')}): {st or 'no stage over 100 ms'}")
        near = [b for b in spans if b[0] < end and b[1] > start]
        for b0, b1, b in sorted(near, key=lambda s: -s[2]["ms"])[:5]:
            out.append(f"    - overlapping {b['k']} {b['n']} {ms(b['ms'])} ({clock(b0)} to {clock(b1)})")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", help="YYYYMMDD (default: today in IST)")
    ap.add_argument("--file", type=Path, help="a timings_YYYYMMDD.jsonl file (default: runtime/performance)")
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--out", type=Path, help="also write the report here")
    args = ap.parse_args()
    day = args.day or datetime.now(IST).strftime("%Y%m%d")
    path = args.file or ROOT / "runtime" / "performance" / f"timings_{day}.jsonl"
    if not path.exists():
        raise SystemExit(f"No timing file at {path}. The app writes one while it runs.")
    text = report(read(path), args.top)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
