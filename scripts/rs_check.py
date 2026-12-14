"""Relative Strength chart: real-data parity, fail-closed probes and paired timings against a running server.

Reads only (GET requests); installs, writes and restarts nothing on the server. Run it against a staging server
started from the candidate branch, not the live checkout:

  .\\.venv\\Scripts\\python.exe -B scripts\\rs_check.py --base http://127.0.0.1:8767
  .\\.venv\\Scripts\\python.exe -B scripts\\rs_check.py --base http://127.0.0.1:8767 --sectors "Banks,Information Technology" --stocks "HDFCBANK,TCS"

What it checks
  1. The published Atlas map and the Rotation workspace for its freeze (clock=daily&date=<freeze>): the reply must be
     that same completed session from the daily clock, or the chart refuses.
  2. Parity: an independent Python join of the two replies (stocks by symbol, sectors by canonical id, the server's
     own slug rule) against the chart's own arithmetic (rs-model.js, run with node on the same saved replies):
     every plotted point, X and R, and every excluded count, for Sectors and Stocks at 5 and 20 sessions.
     Named sectors and stocks are printed with their source values (missing shown as missing, not zero).
  3. Fail-closed probe: a date after the freeze resolves to the freeze's row on the server (a silent fallback); the
     chart's gate must refuse it when it is asked for a different session.
  4. Timings, paired and interleaved (--runs each): the chart's two requests (Atlas map, freeze workspace) against
     the old Rotation page's first request (/api/rotation/workspace?clock=auto) and the /rotation redirect. The first
     freeze-workspace request is reported on its own: it should already be warm (the engine prebuilds the daily
     bundle's last rows). --cold also times one workspace for an older session outside that warm window, which the
     server builds on the request thread (a real cold cost; it runs the same work a user's date pick would).
A JSON receipt goes under runtime/performance/relative_strength/ (git-ignored). Exit 0 when every check passes.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
FAILS: list[str] = []
KNOWN = ("positive", "not_positive")


def check(ok, message):
    print(("PASS: " if ok else "FAIL: ") + message, flush=True)
    if not ok:
        FAILS.append(message)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def get(base, path, follow=True):
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(NoRedirect)
    t0 = time.perf_counter()
    try:
        with opener.open(base + path, timeout=120) as r:
            body, code, headers = r.read(), r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        body, code, headers = e.read() or b"", e.code, dict(e.headers or {})
    ms = (time.perf_counter() - t0) * 1000
    return code, body, headers, ms


def slug_rule():
    try:
        from market_pulse.intelligence.benchmarks import slug
        return slug
    except Exception:  # same rule, if the package cannot be imported here
        def slug(text):
            out = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
            while "--" in out:
                out = out.replace("--", "-")
            return out.strip("-")
        return slug


def python_join(P, R):
    """Independent of rs-model.js: the same contract, written again from the documented rules."""
    slug = slug_rule()
    sid = lambda name: ("sector:" + slug(name)) if isinstance(name, str) and slug(name) else None
    k = len(P["freezes"]) - 1
    col = {c: i for i, c in enumerate(P["columns"])}
    ws = R["workspace"]["stocks"]
    stocks, bad = {}, set()
    for sym in sorted(set(ws) | set(P["cells"])):
        s, a = ws.get(sym), (P["cells"][sym][k] if sym in P["cells"] else None)
        rs, at = sid(s.get("sector")) if s else None, (a[col["sector"]] if a else None)
        state = P["states"][a[col["r_state"]]] if a and a[col["r_state"]] is not None else None
        why, Rv = None, None
        if s is None:
            why = "not_in_rotation"
        elif a is None:
            why = "not_in_atlas"
        elif rs and at and rs != at:
            why = "sector_mismatch"; bad.update((rs, at))
        elif not a[col["eligible"]]:
            why = "ineligible"
        elif state not in KNOWN:
            why = "r_unknown"
        elif a[col["R"]] is None:
            why = "r_contradictory"
        else:
            Rv = a[col["R"]]
        stocks[sym] = {"x5": s.get("rs5_pct") if s else None, "x20": s.get("rs20_pct") if s else None, "R": Rv, "why": why,
                       "sector": s.get("sector") if s else None, "r_state": state}
    rows, dup = {}, set()
    for g in R["workspace"]["groups"]["sector"]:
        if g["id"] in rows:
            dup.add(g["id"])
        rows[g["id"]] = g
    sectors = {}
    for gid in sorted(set(rows) | set(P["sector_points"])):
        g, pt = rows.get(gid), (P["sector_points"][gid][k] if gid in P["sector_points"] else None)
        why, Rv = None, None
        if gid in dup:
            why = "duplicate"
        elif g is None:
            why = "not_in_rotation"
        elif pt is None:
            why = "not_in_atlas"
        elif g.get("thin"):
            why = "thin"
        elif gid in bad:
            why = "membership_mismatch"
        elif pt.get("R") is None:
            why = "no_r"
        else:
            Rv = pt["R"]
        sectors[gid] = {"name": (g or {}).get("name") or gid, "x5": (g or {}).get("rs5"), "x20": (g or {}).get("x"), "R": Rv, "why": why,
                        "cov": {kk: (pt or {}).get(kk) for kk in ("elig", "rk", "inel")}, "valid": (g or {}).get("valid"), "thin": (g or {}).get("thin")}
    layers = {}
    for scope, recs in (("sectors", sectors), ("stocks", stocks)):
        for hz in (5, 20):
            pts, ex = {}, {}
            for rid, r in recs.items():
                why = r["why"] or (None if r["x%d" % hz] is not None else "no_x")
                if why:
                    ex[why] = ex.get(why, 0) + 1
                else:
                    pts[rid] = [r["x%d" % hz], r["R"]]
            layers[f"{scope}:{hz}"] = {"total": len(recs), "excluded": ex, "points": pts}
    return sectors, stocks, layers


def summary(xs):
    xs = sorted(xs)
    return {"n": len(xs), "median_ms": round(statistics.median(xs), 1), "p90_ms": round(xs[int(0.9 * (len(xs) - 1))], 1),
            "max_ms": round(xs[-1], 1)} if xs else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8766")
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--sectors", default="", help="comma-separated sector names to print (default: three)")
    ap.add_argument("--stocks", default="", help="comma-separated symbols to print (default: three)")
    ap.add_argument("--cold", action="store_true", help="also time one older-session workspace (built on the request thread)")
    ap.add_argument("--out", default="runtime/performance/relative_strength")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    receipt = {"base": args.base, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    code, body, _, ms = get(args.base, "/api/rotation/atlas")
    receipt["atlas"] = {"status": code, "ms": round(ms, 1), "bytes": len(body)}
    if code != 200:
        st = json.loads(body or b"{}").get("atlas", {})
        print("The Atlas map is not served:", json.dumps({k: st.get(k) for k in ("state", "detail", "last_good")}))
        print("The chart shows this reason and draws nothing. Nothing else to check until the map is published.")
        receipt["refused"] = st
        (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
        return 2
    P = json.loads(body)
    fz = P["freezes"][-1]
    freeze = fz["session"]
    print(f"Atlas freeze {freeze} · reference {fz.get('reference')} · evidence {fz.get('evidence')} · model {P['model']['version']}")
    receipt["freeze"] = fz

    wpath = f"/api/rotation/workspace?clock=daily&date={freeze}"
    code, wbody, _, first_ms = get(args.base, wpath)
    check(code == 200, f"freeze workspace answered ({code})")
    if code != 200:
        return 1
    R = json.loads(wbody)
    row = R["workspace"]["row"]
    check(row["session"] == freeze, f"workspace session {row['session']} equals the Atlas freeze {freeze}")
    check(not row.get("provisional"), "workspace row is the completed session, not provisional")
    check((R.get("clock") or {}).get("served") == "daily", f"served clock {(R.get('clock') or {}).get('served')} is daily")
    check(R.get("requested_date") == freeze, f"requested_date {R.get('requested_date')} echoes the freeze")
    receipt["workspace_first"] = {"ms": round(first_ms, 1), "bytes": len(wbody)}
    print(f"First freeze-workspace request: {first_ms:.0f} ms (expected warm: the engine prebuilds the daily bundle's last rows)")

    # ---- parity: independent Python join against the chart's own arithmetic
    sectors, stocks, py = python_join(P, R)
    node = shutil.which("node")
    if not node:
        check(False, "node is on PATH (needed to run the chart's own arithmetic)")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            a, w = Path(tmp) / "atlas.json", Path(tmp) / "ws.json"
            a.write_bytes(body); w.write_bytes(wbody)
            js = json.loads(subprocess.run([node, str(ROOT / "scripts" / "rs_dump.mjs"), str(a), str(w)],
                                           capture_output=True, check=True, text=True).stdout)
        check(js["gate"] == "ready", f"chart gate on the real pair: {js['gate']} {js.get('text') or ''}")
        for key, L in py.items():
            J = js.get("layers", {}).get(key, {})
            same_pts = J.get("points") == L["points"]
            check(same_pts, f"{key}: {len(L['points'])} plotted points, X and R identical in Python and the chart")
            if not same_pts:
                diff = sorted(set(L["points"]) ^ set(J.get("points", {})))[:10]
                vals = [k for k in L["points"] if k in J.get("points", {}) and J["points"][k] != L["points"][k]][:10]
                print("   only on one side:", diff, " different values:", vals)
            check(J.get("excluded") == L["excluded"], f"{key}: excluded counts {L['excluded']} identical")
            check(J.get("total") == L["total"], f"{key}: {L['total']} records in both")
        receipt["layers"] = {k: {"plotted": len(v["points"]), "excluded": v["excluded"], "total": v["total"]} for k, v in py.items()}
        receipt["scales"] = {k: {"xHalf": v.get("xHalf"), "yHalf": v.get("yHalf"), "beyond": v.get("beyond")} for k, v in js.get("layers", {}).items()}
        # horizon changes X only
        for scope in ("sectors", "stocks"):
            a5, a20 = py[f"{scope}:5"]["points"], py[f"{scope}:20"]["points"]
            check(all(a5[k][1] == a20[k][1] for k in set(a5) & set(a20)), f"{scope}: R identical at 5 and 20 sessions for every shared point")

    names = [n.strip() for n in args.sectors.split(",") if n.strip()] or [v["name"] for v in list(sectors.values())[:3]]
    syms = [s.strip().upper() for s in args.stocks.split(",") if s.strip()] or [k for k, v in stocks.items() if not v["why"]][:3]
    print("\nNamed sectors (source values; – = missing, never 0):")
    for n in names:
        rec = next((v | {"id": k} for k, v in sectors.items() if v["name"].lower() == n.lower() or k == n), None)
        if not rec:
            print(f"  {n}: not in either reply"); continue
        f = lambda x: "–" if x is None else f"{x:+.2f}"
        print(f"  {rec['name']} ({rec['id']}): X5 {f(rec['x5'])}% X20 {f(rec['x20'])}% R {f(rec['R'])} · Atlas R from {rec['cov']['rk']} of {rec['cov']['elig']} eligible · "
              f"valid {rec['valid']} · {'plotted' if not rec['why'] else 'unavailable: ' + rec['why']}")
    print("Named stocks:")
    for s in syms:
        rec = stocks.get(s)
        if not rec:
            print(f"  {s}: not in either reply"); continue
        f = lambda x: "–" if x is None else f"{x:+.2f}"
        print(f"  {s} ({rec['sector']}): X5 {f(rec['x5'])}% X20 {f(rec['x20'])}% R {f(rec['R'])} gate {rec['r_state']} · {'plotted' if not rec['why'] else 'unavailable: ' + rec['why']}")
    receipt["named"] = {"sectors": names, "stocks": syms}

    # ---- fail-closed probe: a later date silently resolves to the newest row
    later = (date.fromisoformat(freeze) + timedelta(days=7)).isoformat()
    code, lbody, _, _ = get(args.base, f"/api/rotation/workspace?clock=daily&date={later}")
    if code == 200:
        L2 = json.loads(lbody)
        print(f"Probe: asking for {later} returned session {L2['workspace']['row']['session']} with requested_date {L2.get('requested_date')}")
        check(L2.get("requested_date") != L2["workspace"]["row"]["session"], "the server's fallback is visible in the reply (requested_date differs from the session)")
        if node:
            with tempfile.TemporaryDirectory() as tmp:
                a, w = Path(tmp) / "atlas.json", Path(tmp) / "ws.json"
                Pfake = dict(P, freezes=[dict(fz, session=later)])
                a.write_text(json.dumps(Pfake)); w.write_bytes(lbody)
                js2 = json.loads(subprocess.run([node, str(ROOT / "scripts" / "rs_dump.mjs"), str(a), str(w)], capture_output=True, check=True, text=True).stdout)
            check(js2["gate"] == "refused", f"the chart refuses a reply for another session ({js2.get('text')})")

    # ---- paired, interleaved timings
    series = {"chart_atlas": [], "chart_workspace": [], "legacy_workspace_auto": [], "legacy_rotation_redirect": []}
    sizes = {}
    for i in range(args.runs):
        order = [("chart_atlas", "/api/rotation/atlas", True), ("chart_workspace", wpath, True),
                 ("legacy_workspace_auto", "/api/rotation/workspace?clock=auto", True), ("legacy_rotation_redirect", "/rotation", False)]
        if i % 2:
            order = order[2:] + order[:2]
        for name, path, follow in order:
            c, b, h, ms = get(args.base, path, follow)
            series[name].append(ms)
            sizes[name] = len(b)
            if name == "legacy_rotation_redirect":
                ok = c in (301, 302, 303, 307) and str(h.get("Location", "")).startswith("/#rotation")
                if i == 0:
                    check(ok, f"/rotation redirects to the tab ({c} {h.get('Location')})")
    receipt["timings"] = {k: summary(v) | {"bytes": sizes.get(k)} for k, v in series.items()}
    pair_new = [a + b for a, b in zip(series["chart_atlas"], series["chart_workspace"])]
    receipt["timings"]["chart_pair_total"] = summary(pair_new)
    receipt["timings"]["paired_difference_ms"] = summary([a - b for a, b in zip(series["chart_workspace"], series["legacy_workspace_auto"])])
    print("\nTimings (ms):")
    for k, v in receipt["timings"].items():
        print(f"  {k:28s} {json.dumps(v)}")
    if args.cold:
        sessions = sorted({p[0] for g in R["workspace"]["groups"]["sector"] for p in (g.get("trail") or []) if p})
        older = sessions[0] if sessions else None
        if older:
            c, b, _, ms = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}")
            c2, b2, _, ms2 = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}")
            receipt["cold"] = {"session": older, "first_ms": round(ms, 1), "second_ms": round(ms2, 1), "status": [c, c2]}
            print(f"Cold build for {older}: first {ms:.0f} ms, then cached {ms2:.0f} ms")
    receipt["failures"] = FAILS
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(f"\n{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
