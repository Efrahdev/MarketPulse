"""Relative Strength chart: real-data parity, evidence binding, fail-closed probes and paired timings.

Reads only (GET requests); installs, writes and restarts nothing on the server. Run it against an ISOLATED offline
instance started from the candidate commit on a copy of the data (see CLAUDE.md, "Relative Strength: isolated QA"),
never the live dashboard. The live ports 8766 (dashboard) and 8767 (Control Centre) are refused unless --allow-production-port is given.

  python -B scripts/rs_check.py --base http://127.0.0.1:8768
  python -B scripts/rs_check.py --base http://127.0.0.1:8768 --legacy-base http://127.0.0.1:8769 --runs 30
  python -B scripts/rs_check.py --base http://127.0.0.1:8768 --sectors "Banks,Information Technology" --stocks "HDFCBANK,TCS"

What it checks (every check prints PASS or FAIL; exit 0 only when all pass)
  1. Evidence binding (MPZ finding 1). The Atlas map, its status and the prepared workspace for its freeze
     (clock=daily&date=<freeze>&prepared=1): the status must be ready for exactly this map and name the daily
     Rotation snapshot row it was built for (target.daily_snapshot_id); the workspace's meta.snapshot_id must be that
     same row, on the daily clock, for the freeze session, nothing provisional. The two sources' fingerprints are
     reported, never compared with each other.
  2. Populated real data. Matched identities are non-empty: stocks present in both replies, sectors present in both,
     and every layer (Sectors/Stocks at 5/20 sessions) plots at least one point.
  3. Parity: an independent Python join (written again from the documented rules, sharing no code with the chart)
     against the chart's own arithmetic (rs-model.js, run with node on the same saved replies): every plotted point,
     X and R, every identity's reason and every excluded count, for Sectors and Stocks at 5 and 20 sessions.
  4. Fail-closed probes (MPZ finding 2), the chart's own gate on altered copies of the real replies: a later date
     the server silently resolves; a different snapshot row (same-day correction) on either side; a status naming no
     row; provisional; each missing clock, date, provisional and snapshot marker; a string "false"; a string "false"
     eligibility; a stock with no sector; zero supported members with a finite sector R. Each must refuse or
     exclude, with its reason.
  5. Prepared-only (MPZ finding 3): prepared=1 for an older session the engine did not warm answers 503
     {"prepared": false} twice in a row, proving the server built nothing on the request; the freeze answers 200
     (a cache hit by construction, since prepared=1 never builds). --cold then times the old build path once.
  6. Timings, paired and interleaved (--runs each, alternating order): the chart's three requests (map, status,
     prepared workspace) and their total, against the old Rotation page's first request
     (/api/rotation/workspace?clock=auto, on --legacy-base when given, else on --base) and the /rotation redirect.
     p50 and p95 for each series and for the paired differences. Request count per chart load: 3.
A JSON receipt (with the candidate commit) goes under runtime/performance/relative_strength/ (git-ignored).
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
FAILS: list[str] = []
KNOWN = ("positive", "not_positive")
# ports the live install already uses: 8766 the dashboard session, 8767 the Control Centre
RESERVED_PORTS = {8766: "the live dashboard", 8767: "the Control Centre"}


def check(ok, message):
    print(("PASS: " if ok else "FAIL: ") + message, flush=True)
    if not ok:
        FAILS.append(message)
    return bool(ok)


def refuse_production(base, allow):
    """The checks are for a disposable isolated instance. The live install's ports (8766, 8767) are refused by default."""
    u = urllib.parse.urlsplit(base)
    port = u.port or (443 if u.scheme == "https" else 80)
    if port in RESERVED_PORTS and not allow:
        sys.exit(f"Refusing {base}: port {port} is {RESERVED_PORTS[port]}. Start an isolated offline instance "
                 f"(see CLAUDE.md, Relative Strength: isolated QA) or pass --allow-production-port deliberately.")
    if u.hostname not in ("127.0.0.1", "localhost", "::1") and not allow:
        sys.exit(f"Refusing {base}: only a local isolated instance is checked.")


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
    except Exception:  # the same rule, if the package cannot be imported here
        def slug(text):
            out = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
            while "--" in out:
                out = out.replace("--", "-")
            return out.strip("-")
        return slug


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def python_join(P, R):
    """Independent of rs-model.js: the same documented contract, written again. Returns (sectors, stocks, layers)."""
    slug = slug_rule()
    sid = lambda name: ("sector:" + slug(name)) if isinstance(name, str) and slug(name) else None
    k = len(P["freezes"]) - 1
    col = {c: i for i, c in enumerate(P["columns"])}
    names = {s["id"]: s.get("name") for s in P.get("sectors") or [] if isinstance(s, dict) and isinstance(s.get("id"), str)}
    ws = R["workspace"]["stocks"]
    stocks, bad = {}, set()
    for sym in sorted(set(ws) | set(P["cells"])):
        s = ws.get(sym)
        a = P["cells"][sym][k] if sym in P["cells"] else None
        rs = sid(s.get("sector")) if isinstance(s, dict) else None
        at = a[col["sector"]] if isinstance(a, list) and isinstance(a[col["sector"]], str) and a[col["sector"]] else None
        elig = a[col["eligible"]] if isinstance(a, list) else None
        ix = a[col["r_state"]] if isinstance(a, list) else None
        state = P["states"][ix] if is_int(ix) and 0 <= ix < len(P["states"]) else None
        why, Rv = None, None
        if not isinstance(s, dict):
            why = "not_in_rotation"
        elif not isinstance(a, list):
            why = "not_in_atlas"
        elif not rs or not at:
            why = "no_sector"
        elif at not in names:
            why = "unknown_sector"
        elif rs != at:
            why = "sector_mismatch"
            bad.update((rs, at))
        elif not isinstance(elig, bool):
            why = "bad_eligibility"
        elif not elig:
            why = "ineligible"
        elif ix is not None and not (is_int(ix) and 0 <= ix < len(P["states"])):
            why = "bad_state"
        elif state not in KNOWN:
            why = "r_unknown"
        elif not is_num(a[col["R"]]):
            why = "r_contradictory"
        else:
            Rv = a[col["R"]]
        # X from the same Atlas run as R (tracker item 14): the map's x5 / x20 columns, never the workspace RS
        x5 = a[col["x5"]] if isinstance(a, list) and "x5" in col else None
        x20 = a[col["x20"]] if isinstance(a, list) and "x20" in col else None
        stocks[sym] = {"x5": x5 if is_num(x5) else None, "x20": x20 if is_num(x20) else None, "R": Rv, "why": why,
                       "sector": s.get("sector") if isinstance(s, dict) else None, "r_state": state,
                       "both": isinstance(s, dict) and isinstance(a, list)}
    rows, dup = {}, set()
    for g in R["workspace"]["groups"]["sector"]:
        if g["id"] in rows:
            dup.add(g["id"])
        rows[g["id"]] = g
    sectors = {}
    for gid in sorted(set(rows) | set(P["sector_points"])):
        g = rows.get(gid)
        pt = P["sector_points"][gid][k] if gid in P["sector_points"] else None
        named = lambda nm: isinstance(nm, str) and sid(nm) == gid
        support = (pt is not None and is_int(pt.get("rk")) and is_int(pt.get("elig")) and 1 <= pt["rk"] <= pt["elig"])
        why, Rv = None, None
        if gid in dup:
            why = "duplicate"
        elif g is None:
            why = "not_in_rotation"
        elif pt is None:
            why = "not_in_atlas"
        elif not named(g.get("name")) or (gid in names and not named(names[gid])):
            why = "bad_identity"
        elif not isinstance(g.get("thin"), bool) or not is_int(g.get("valid")) or g["valid"] < 0:
            why = "bad_flags"
        elif g["thin"] or g["valid"] < 1:
            why = "thin"
        elif gid in bad:
            why = "membership_mismatch"
        elif not is_num(pt.get("R")):
            why = "no_r"
        elif not support:
            why = "no_support"
        else:
            Rv = pt["R"]
        x5, x20 = (pt or {}).get("x5"), (pt or {}).get("x20")
        sectors[gid] = {"name": (g or {}).get("name") or names.get(gid) or gid, "x5": x5 if is_num(x5) else None,
                        "x20": x20 if is_num(x20) else None, "R": Rv, "why": why,
                        "cov": {kk: (pt or {}).get(kk) for kk in ("elig", "rk", "inel")}, "valid": (g or {}).get("valid"),
                        "thin": (g or {}).get("thin"), "both": g is not None and pt is not None}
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


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def summary(xs):
    return {"n": len(xs), "p50_ms": round(pct(xs, 0.5), 1), "p95_ms": round(pct(xs, 0.95), 1),
            "mean_ms": round(statistics.fmean(xs), 1), "max_ms": round(max(xs), 1)} if xs else None


class Node:
    """Runs the chart's own gate and arithmetic (scripts/rs_dump.mjs) on saved replies."""

    def __init__(self):
        self.exe = shutil.which("node")

    def run(self, P, S, R):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, obj in (("atlas", P), ("status", S), ("ws", R)):
                p = Path(tmp) / f"{name}.json"
                p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
                paths.append(str(p))
            done = subprocess.run([self.exe, str(ROOT / "scripts" / "rs_dump.mjs"), *paths], capture_output=True, text=True)
            if done.returncode:
                raise RuntimeError(done.stderr[-2000:])
            return json.loads(done.stdout)


def candidate_commit():
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="the isolated candidate instance, e.g. http://127.0.0.1:8768")
    ap.add_argument("--legacy-base", default="", help="an isolated baseline instance (the old Rotation page), e.g. :8769")
    ap.add_argument("--allow-production-port", action="store_true", help="permit ports 8766 and 8767 (not for QA)")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--sectors", default="", help="comma-separated sector names to print (default: three)")
    ap.add_argument("--stocks", default="", help="comma-separated symbols to print (default: three)")
    ap.add_argument("--cold", action="store_true", help="also time one older-session workspace on the old build path")
    ap.add_argument("--out", default="runtime/performance/relative_strength")
    args = ap.parse_args()
    refuse_production(args.base, args.allow_production_port)
    legacy = args.legacy_base or args.base
    if args.legacy_base:
        refuse_production(args.legacy_base, args.allow_production_port)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    receipt = {"base": args.base, "legacy_base": legacy, "candidate_commit": candidate_commit(), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    node = Node()
    if not check(node.exe, "node is on PATH (it runs the chart's own arithmetic)"):
        return 1

    def finish():
        receipt["failures"] = FAILS
        (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
        print(f"\n{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
        return 1 if FAILS else 0

    # ---- 1. evidence binding
    code, abody, _, ms = get(args.base, "/api/rotation/atlas")
    receipt["atlas"] = {"status": code, "ms": round(ms, 1), "bytes": len(abody)}
    if not check(code == 200, f"the Atlas map is served ({code})"):
        st = json.loads(abody or b"{}").get("atlas", {})
        print("Atlas status:", json.dumps({k: st.get(k) for k in ("state", "detail", "last_good")}))
        return finish()
    P = json.loads(abody)
    fz = P["freezes"][-1]
    freeze = fz["session"]
    code, sbody, _, _ = get(args.base, "/api/rotation/atlas/status")
    S = json.loads(sbody or b"{}").get("atlas") or {}
    target = S.get("target") or {}
    check(code == 200 and S.get("state") == "ready", f"Atlas status is ready ({code}, {S.get('state')})")
    check((S.get("model_version"), S.get("source_fingerprint"), S.get("published_at")) ==
          (P["model"]["version"], P["source"]["fingerprint"], P["published_at"]), "the status names exactly the map in hand")
    check(target.get("session") == freeze, f"status target session {target.get('session')} is the freeze {freeze}")
    snap = target.get("daily_snapshot_id")
    check(is_int(snap) and snap > 0, f"status target names the daily Rotation snapshot row ({snap})")
    wpath = f"/api/rotation/workspace?clock=daily&date={freeze}&prepared=1"
    code, wbody, _, first_ms = get(args.base, wpath)
    if not check(code == 200, f"prepared freeze workspace answered from the cache ({code})"):
        print(wbody[:400])
        return finish()
    R = json.loads(wbody)
    meta, clock, row = R.get("meta") or {}, R.get("clock") or {}, R["workspace"]["row"]
    check(meta.get("snapshot_id") == snap, f"workspace meta.snapshot_id {meta.get('snapshot_id')} is the row the map was built for ({snap})")
    check((meta.get("clock"), clock.get("served")) == ("daily", "daily"), f"daily clock ({meta.get('clock')}, {clock.get('served')})")
    check(meta.get("session") == row.get("session") == clock.get("generation_session") == R.get("requested_date") == freeze,
          f"one session everywhere: meta {meta.get('session')}, row {row.get('session')}, generation {clock.get('generation_session')}, asked {R.get('requested_date')}, freeze {freeze}")
    check(meta.get("provisional") is False and row.get("provisional") is False and clock.get("provisional") is False, "nothing provisional (typed false on meta, row and clock)")
    receipt["binding"] = {"freeze": freeze, "daily_snapshot_id": snap, "atlas_fingerprint": P["source"]["fingerprint"],
                          "atlas_model": P["model"]["version"], "rotation_model": meta.get("model_version"),
                          "note": "fingerprints reported, never compared across sources"}
    receipt["workspace_first"] = {"ms": round(first_ms, 1), "bytes": len(wbody)}
    print(f"Freeze {freeze} · daily snapshot {snap} · reference {fz.get('reference')} · first prepared request {first_ms:.0f} ms")

    # ---- 2 and 3. populated data, parity
    sectors, stocks, py = python_join(P, R)
    js = node.run(abody, S, wbody)
    check(js["gate"] == "ready", f"the chart's gate on the real pair: {js['gate']} {js.get('text') or ''}")
    matched_st = sorted(k for k, v in stocks.items() if v["both"])
    matched_se = sorted(k for k, v in sectors.items() if v["both"])
    check(len(matched_st) > 0, f"matched stock identities (in both replies): {len(matched_st)} of {len(stocks)}")
    check(len(matched_se) > 0, f"matched sector identities (in both replies): {len(matched_se)} of {len(sectors)}")
    for key, L in py.items():
        check(len(L["points"]) > 0, f"{key}: populated ({len(L['points'])} plotted of {L['total']})")
        J = js.get("layers", {}).get(key, {})
        same = J.get("points") == L["points"]
        check(same, f"{key}: every plotted identity, X and R identical in Python and the chart")
        if not same:
            diff = sorted(set(L["points"]) ^ set(J.get("points", {})))[:10]
            vals = [k for k in L["points"] if k in J.get("points", {}) and J["points"][k] != L["points"][k]][:10]
            print("   only on one side:", diff, " different values:", vals)
        check(J.get("excluded") == L["excluded"], f"{key}: excluded counts identical {L['excluded']}")
        check(J.get("total") == L["total"], f"{key}: {L['total']} records in both")
    pywhy = {**{"sector:" + k: v["why"] for k, v in sectors.items()}, **{"stock:" + k: v["why"] for k, v in stocks.items()}}
    check(js.get("why") == pywhy, f"every identity's reason identical ({len(pywhy)} identities)")
    for scope in ("sectors", "stocks"):
        a5, a20 = py[f"{scope}:5"]["points"], py[f"{scope}:20"]["points"]
        check(all(a5[k][1] == a20[k][1] for k in set(a5) & set(a20)), f"{scope}: R identical at 5 and 20 sessions")
    receipt["layers"] = {k: {"plotted": len(v["points"]), "excluded": v["excluded"], "total": v["total"]} for k, v in py.items()}
    receipt["matched"] = {"stocks": len(matched_st), "sectors": len(matched_se)}
    receipt["scales"] = {k: {"xHalf": v.get("xHalf"), "yHalf": v.get("yHalf"), "beyond": v.get("beyond")} for k, v in js.get("layers", {}).items()}

    names = [n.strip() for n in args.sectors.split(",") if n.strip()] or [sectors[k]["name"] for k in matched_se[:3]]
    syms = [s.strip().upper() for s in args.stocks.split(",") if s.strip()] or [k for k in matched_st if not stocks[k]["why"]][:3]
    f = lambda x: "–" if x is None else f"{x:+.2f}"
    print("\nNamed sectors (source values; – = missing, never 0):")
    for n in names:
        rec = next((v | {"id": k} for k, v in sectors.items() if v["name"].lower() == n.lower() or k == n), None)
        if not rec:
            print(f"  {n}: not in either reply")
            continue
        print(f"  {rec['name']} ({rec['id']}): relative log return 5 {f(rec['x5'])}% 20 {f(rec['x20'])}% · Atlas R {f(rec['R'])} "
              f"(median over {rec['cov']['rk']} of {rec['cov']['elig']} eligible with a supported R) · Rotation valid {rec['valid']} · "
              f"{'plotted' if not rec['why'] else 'unavailable: ' + rec['why']}")
    print("Named stocks:")
    for s in syms:
        rec = stocks.get(s)
        if not rec:
            print(f"  {s}: not in either reply")
            continue
        print(f"  {s} ({rec['sector']}): relative log return 5 {f(rec['x5'])}% 20 {f(rec['x20'])}% · Atlas R {f(rec['R'])} gate {rec['r_state']} · "
              f"{'plotted' if not rec['why'] else 'unavailable: ' + rec['why']}")
    receipt["named"] = {"sectors": names, "stocks": syms}

    # ---- 4. fail-closed probes on altered copies of the real replies
    def refused(label, R2, pattern, S2=None):
        g = node.run(abody, S if S2 is None else S2, R2)
        check(g["gate"] == "refused" and pattern.lower() in (g.get("text") or "").lower(), f"probe {label}: refused ({(g.get('text') or '')[:110]})")

    base_R = json.loads(wbody)

    def alt(fn):
        R2 = copy.deepcopy(base_R)
        fn(R2)
        return R2

    later = (date.fromisoformat(freeze) + timedelta(days=7)).isoformat()
    code, lbody, _, _ = get(args.base, f"/api/rotation/workspace?clock=daily&date={later}&prepared=1")
    if code == 200:
        L2 = json.loads(lbody)
        print(f"Probe: asking for {later} returned session {L2['workspace']['row']['session']}, requested_date {L2.get('requested_date')}")
        refused("a later date the server resolved to the freeze", L2, "request for")
    else:
        print(f"Probe: a later date answered {code} (no silent fallback)")
    refused("same-day correction (another snapshot row)", alt(lambda r: r["meta"].update(snapshot_id=snap + 1)), "snapshot")
    refused("the map retargeted to a newer row than the workspace", base_R, "snapshot", S2=dict(S, target=dict(target, daily_snapshot_id=snap + 1)))
    refused("a status naming no snapshot row", base_R, "does not name", S2=dict(S, target={k: v for k, v in target.items() if k != "daily_snapshot_id"}))
    refused("provisional meta", alt(lambda r: r["meta"].update(provisional=True)), "provisional")
    for where, key in (("clock", "served"), ("clock", "provisional"), ("clock", "generation_session"), ("meta", "provisional"),
                       ("meta", "snapshot_id"), ("meta", "session"), ("meta", "clock")):
        refused(f"missing {where}.{key}", alt(lambda r, w=where, k=key: r[w].pop(k)), "lacks")
    refused("missing row.provisional", alt(lambda r: r["workspace"]["row"].pop("provisional")), "lacks")
    refused("missing requested_date", alt(lambda r: r.pop("requested_date")), "does not echo")
    refused("string 'false' provisional", alt(lambda r: r["clock"].update(provisional="false")), "lacks")
    if syms:
        sym = syms[0]
        Pm = json.loads(abody)
        col = {c: i for i, c in enumerate(Pm["columns"])}
        Pm["cells"][sym][-1][col["eligible"]] = "false"
        g = node.run(Pm, S, wbody)
        check(g["gate"] == "ready" and g["why"].get("stock:" + sym) == "bad_eligibility",
              f"probe string 'false' eligibility on {sym}: excluded as bad_eligibility ({g['why'].get('stock:' + sym)})")
        g = node.run(abody, S, alt(lambda r: r["workspace"]["stocks"][sym].pop("sector", None)))
        check(g["why"].get("stock:" + sym) == "no_sector", f"probe {sym} with no sector: excluded as no_sector ({g['why'].get('stock:' + sym)})")
    plotted_se = [k for k in matched_se if not sectors[k]["why"]]
    if plotted_se:
        gid = plotted_se[0]
        Pm = json.loads(abody)
        Pm["sector_points"][gid][-1]["rk"] = 0
        g = node.run(Pm, S, wbody)
        check(g["why"].get("sector:" + gid) == "no_support", f"probe zero supported members with a finite R on {gid}: excluded ({g['why'].get('sector:' + gid)})")

    # ---- 5. prepared-only: a row the engine never warmed is not built on the request
    trail = sorted({p[0] for g in R["workspace"]["groups"]["sector"] for p in (g.get("trail") or []) if p})
    older = trail[0] if trail else None
    if check(older and older != freeze, f"an older session for the prepared-only probe ({older})"):
        c1, b1, _, _ = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}&prepared=1")
        c2, _, _, _ = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}&prepared=1")
        j1 = json.loads(b1 or b"{}")
        check(c1 == 503 and j1.get("prepared") is False and c2 == 503,
              f"prepared=1 for {older} (never warmed): 503 not prepared twice, nothing built on the request ({c1}, {c2})")
        receipt["prepared_probe"] = {"session": older, "status": [c1, c2]}
        if args.cold:
            c, _, _, ms1 = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}")
            c3, _, _, ms3 = get(args.base, f"/api/rotation/workspace?clock=daily&date={older}&prepared=1")
            receipt["cold"] = {"session": older, "old_path_build_ms": round(ms1, 1), "then_prepared_ms": round(ms3, 1), "status": [c, c3]}
            check(c == 200 and c3 == 200, f"after the old path built {older} ({ms1:.0f} ms), prepared=1 answers 200 ({ms3:.0f} ms)")

    # ---- 6. paired, interleaved timings
    plan = [("chart_atlas", args.base, "/api/rotation/atlas", True), ("chart_status", args.base, "/api/rotation/atlas/status", True),
            ("chart_workspace_prepared", args.base, wpath, True), ("legacy_workspace_auto", legacy, "/api/rotation/workspace?clock=auto", True),
            ("rotation_redirect", args.base, "/rotation", False)]
    series = {name: [] for name, *_ in plan}
    codes = {name: set() for name, *_ in plan}
    for i in range(args.runs):
        order = plan if i % 2 == 0 else plan[3:] + plan[:3]
        for name, base, path, follow in order:
            c, _, h, ms = get(base, path, follow)
            series[name].append(ms)
            codes[name].add(c)
            if name == "rotation_redirect" and i == 0:
                check(c in (301, 302, 303, 307) and str(h.get("Location", "")).startswith("/#rotation"), f"/rotation redirects to the tab ({c} {h.get('Location')})")
    for name in ("chart_atlas", "chart_status", "chart_workspace_prepared"):
        check(codes[name] == {200}, f"{name}: every timed request answered 200 (prepared=1 answers only from the cache) {sorted(codes[name])}")
    chart = [a + b + c for a, b, c in zip(series["chart_atlas"], series["chart_status"], series["chart_workspace_prepared"])]
    receipt["timings"] = {k: summary(v) for k, v in series.items()}
    receipt["timings"]["chart_three_requests_total"] = summary(chart)
    receipt["timings"]["paired_chart_total_minus_legacy_first_request"] = summary([a - b for a, b in zip(chart, series["legacy_workspace_auto"])])
    receipt["timings"]["paired_prepared_minus_legacy_first_request"] = summary(
        [a - b for a, b in zip(series["chart_workspace_prepared"], series["legacy_workspace_auto"])])
    receipt["requests_per_chart_load"] = 3
    print("\nTimings (ms):")
    for k, v in receipt["timings"].items():
        print(f"  {k:48s} {json.dumps(v)}")
    return finish()


if __name__ == "__main__":
    raise SystemExit(main())
