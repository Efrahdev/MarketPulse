"""Forward Atlas latest-freeze coverage: read ONE published map body and count the latest freeze (read-only).

It never computes, opens a database or writes anything. Give it the running app (one GET of /api/rotation/atlas)
or a saved body file. It prints the latest freeze's session, the map's identity (model version, source fingerprint,
published_at) and the stock-level counts the release reconciles: eligible, L known, R known, paired (both known),
L and R positive, and plotted sectors. Known means a gate state of positive or not_positive.

  .venv\\Scripts\\python.exe -B scripts\\atlas_latest_check.py --base http://127.0.0.1:8766 ^
      --expect session=2026-12-11,eligible=218,R=206,L=183,paired=178,sectors=13

Exit codes: 0 counts printed (and every --expect value matched), 1 a mismatch or no map, 2 bad arguments.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

KNOWN = ("positive", "not_positive")
KEYS = ("session", "eligible", "L", "R", "paired", "L_positive", "R_positive", "sectors")


def counts(P):
    """Stock-level counts of the latest freeze in a published body (atlas.build output)."""
    cols = P["columns"]
    il, ir, ie = cols.index("l_state"), cols.index("r_state"), cols.index("eligible")
    states = P["states"]
    i = len(P["freezes"]) - 1
    out = {k: 0 for k in KEYS if k != "session"}
    out["session"] = P["freezes"][i]["session"]
    for rows in P["cells"].values():
        c = rows[i]
        if not c[ie]:
            continue
        ls, rs = states[c[il]], states[c[ir]]
        out["eligible"] += 1
        out["L"] += ls in KNOWN
        out["R"] += rs in KNOWN
        out["paired"] += ls in KNOWN and rs in KNOWN
        out["L_positive"] += ls == "positive"
        out["R_positive"] += rs == "positive"
    out["sectors"] = sum(1 for pts in P["sector_points"].values() if pts[i].get("q"))
    return out


def identity(P):
    f = P["freezes"][-1]
    return {"model_version": P["model"]["version"], "source_fingerprint": P["source"]["fingerprint"],
            "published_at": P.get("published_at"), "reference": f.get("reference"), "evidence": f.get("evidence"),
            "first": P["source"].get("first"), "last": P["source"].get("last"), "sessions": P["source"].get("sessions")}


def parse_expect(text):
    want = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        if k not in KEYS or not v.strip():
            raise ValueError(f"--expect: unknown or empty key {k!r} (use {', '.join(KEYS)})")
        want[k] = v.strip() if k == "session" else int(v)
    return want


def fetch(base, timeout=30):
    req = urllib.request.Request(base.rstrip("/") + "/api/rotation/atlas", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--base", help="the running app, e.g. http://127.0.0.1:8766 (one GET)")
    src.add_argument("--body", help="a saved /api/rotation/atlas body")
    ap.add_argument("--expect", default="", help="comma-separated key=value, keys: " + ", ".join(KEYS))
    a = ap.parse_args(argv)
    try:
        want = parse_expect(a.expect)
    except ValueError as exc:
        print("REFUSED:", exc)
        return 2
    if a.base:
        code, raw = fetch(a.base)
        if code != 200:
            try:
                detail = json.loads(raw).get("atlas")
            except ValueError:
                detail = raw[:200]
            print("NO MAP:", code, json.dumps(detail, sort_keys=True, default=str))
            return 1
    else:
        with open(a.body, "rb") as f:
            raw = f.read()
    P = json.loads(raw)
    got = counts(P)
    print("identity", json.dumps(identity(P), sort_keys=True))
    print("latest", json.dumps(got, sort_keys=True))
    bad = {k: (v, got[k]) for k, v in want.items() if got[k] != v}
    for k, (w, g) in bad.items():
        print(f"MISMATCH {k}: expected {w}, got {g}")
    if want:
        print("PASS" if not bad else "FAIL")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
