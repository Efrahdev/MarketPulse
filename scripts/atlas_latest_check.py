"""Forward Atlas latest-freeze coverage: count the latest freeze of one map and reconcile it (read-only).

Three sources, each writing nothing:
  --base URL    the running app: one GET of /api/rotation/atlas. Computes nothing.
  --body FILE   a saved /api/rotation/atlas body. Computes nothing.
  --db FILE --through DATE
                an EXISTING database file that is not the live one (a routine nightly backup), opened read-only. Runs
                the producer's own code in this process, exactly as the app does after a daily publication:
                atlas_warmstart.inputs (database tail + frozen archive prefix, current roster assumed) then
                atlas_latest.prepare. No copy, no second handle to the live database, no write anywhere.
It prints the latest freeze's session, the map's identity (model version, source fingerprint, published_at) and the
stock-level counts the release reconciles: eligible, L known, R known, paired (both known), L and R positive, and
plotted sectors. Known means a gate state of positive or not_positive.

  .venv\\Scripts\\python.exe -B scripts\\atlas_latest_check.py --base http://127.0.0.1:8766 ^
      --expect session=2026-12-11,eligible=218,R=206,L=183,paired=178,sectors=13
  .venv\\Scripts\\python.exe -B scripts\\atlas_latest_check.py --db <live>\\data\\backups\\<backup>.duckdb ^
      --through 2026-12-11 --expect session=2026-12-11,eligible=218,R=206,L=183,paired=178,sectors=13

Exit codes: 0 counts printed (and every --expect value matched), 1 a mismatch or no map, 2 bad arguments.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]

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


def live_file(path):
    """True for the app's operating database (data/database/market_pulse.duckdb), which --db never opens."""
    p = Path(path)
    return p.name.lower() == "market_pulse.duckdb" and p.parent.name.lower() == "database"


ROSTER = ("universe.json", "stock_reference.csv", "nse_industries.csv", "nse_macro_sectors.csv")


def roster_files(root=ROOT):
    """sha256 of the configuration files the producer reads as the current roster (compare with the live checkout)."""
    import hashlib
    return {n: hashlib.sha256((Path(root) / "config" / n).read_bytes()).hexdigest()[:16] for n in ROSTER}


def from_db(path, through, manifest=None, zips=None):
    """The latest-only map body the producer would publish for this database file (opened read-only)."""
    import duckdb
    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from market_pulse.intelligence import atlas_inputs, atlas_latest, atlas_warmstart, membership_history
    cfg = atlas_warmstart.config() or {}
    cfg = {"manifest": manifest or cfg.get("manifest"), "zip_dir": zips or cfg.get("zip_dir")}
    if not cfg["manifest"] or not cfg["zip_dir"]:
        cfg = None                                     # as the app: no warm-start configured, database alone
    assumed = membership_history.runtime_observation(lambda: datetime.now(timezone.utc))
    with duckdb.connect(str(path), read_only=True) as conn:
        m, _ = atlas_warmstart.inputs(conn, through, assumed=assumed, cfg=cfg)
    prepared = atlas_latest.prepare(m, effective=atlas_inputs.effective_time, session=through)
    return prepared.body_at(datetime.now(timezone.utc))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--base", help="the running app, e.g. http://127.0.0.1:8766 (one GET)")
    src.add_argument("--body", help="a saved /api/rotation/atlas body")
    src.add_argument("--db", help="an existing non-live database file (a nightly backup), opened read-only")
    ap.add_argument("--through", help="with --db: the latest session to include (YYYY-MM-DD)")
    ap.add_argument("--manifest", help="with --db: warm-start manifest (default: config/atlas.json)")
    ap.add_argument("--zips", help="with --db: cash bhavcopy ZIP folder (default: config/atlas.json)")
    ap.add_argument("--expect", default="", help="comma-separated key=value, keys: " + ", ".join(KEYS))
    a = ap.parse_args(argv)
    try:
        want = parse_expect(a.expect)
    except ValueError as exc:
        print("REFUSED:", exc)
        return 2
    if a.db:
        if live_file(a.db):
            print("REFUSED: --db never opens the operating database; give a nightly backup file")
            return 2
        if not a.through or not Path(a.db).is_file():
            print("REFUSED: --db needs an existing file and --through YYYY-MM-DD")
            return 2
        try:
            print("roster", json.dumps(roster_files(), sort_keys=True))
            raw = from_db(a.db, date.fromisoformat(a.through), a.manifest, a.zips)
        except Exception as exc:                       # warm-start unavailable, empty map, bad file: no map
            print("NO MAP:", type(exc).__name__, exc)
            return 1
    elif a.base:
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
