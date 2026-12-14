"""Forward Atlas on an immutable database COPY: database history alone versus the frozen archive warm-start.

Read-only (the copy is opened read_only; ZIPs are only read; nothing is written). Prints, for the latest freeze of
each side: sessions, eligible, L known, R known, paired, sectors plotted and stage counts, then the cost of each
publication step (archive prefix cold and cached, join, inputs, kernels, payload). Exit 0 when the warm-started map
is not empty, 1 when it is empty, 2 when the warm-start is unavailable (with the reason).

  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_warmstart_check.py --db <immutable copy>.duckdb --through 2026-12-11
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.intelligence import atlas, atlas_inputs, atlas_warmstart as ws, membership_history  # noqa: E402


def summary(m, label):
    t0 = time.perf_counter()
    cells = atlas.compute(m)
    t1 = time.perf_counter()
    p = atlas.build(m, cells, published_at=datetime.now(timezone.utc))
    body = atlas.encode(p)
    t2 = time.perf_counter()
    k = len(p["freezes"]) - 1
    el = [seq[k] for seq in p["cells"].values() if seq[k][5]]
    stages = Counter(atlas.stage(p["states"][c[2]], p["states"][c[3]]) or "unk" for c in el)
    plotted = sum(1 for pts in p["sector_points"].values() if pts[k]["q"])
    row = {"side": label, "sessions": p["source"]["sessions"], "first": p["source"]["first"],
           "last": p["source"]["last"], "eligible": len(el), "L_known": sum(c[0] is not None for c in el),
           "R_known": sum(c[1] is not None for c in el),
           "paired": sum(c[0] is not None and c[1] is not None for c in el),
           "sectors_plotted": plotted, "sectors": len(p["sector_points"]), "stages": dict(stages),
           "kernels_ms": round((t1 - t0) * 1000), "payload_ms": round((t2 - t1) * 1000), "bytes": len(body)}
    print(json.dumps(row))
    return row


def main(argv=None):
    import duckdb
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=None, help="a nightly backup or copy (default: the newest verified backup; never the live database)")
    ap.add_argument("--through", required=True)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--zips", type=Path)
    args = ap.parse_args(argv)
    if not args.db.is_file():
        ap.error(f"{args.db} not found")
    cfg = ws.config() or {}
    cfg = {"manifest": args.manifest or cfg.get("manifest"), "zip_dir": args.zips or cfg.get("zip_dir")}
    if not cfg["manifest"] or not cfg["zip_dir"]:
        ap.error("no warm-start configured: pass --manifest and --zips")
    through = date.fromisoformat(args.through)
    assumed = membership_history.runtime_observation(lambda: datetime.now(timezone.utc))
    from market_pulse.storage import research
    with research.connect(args.db) as conn:
        t = time.perf_counter()
        alone = atlas_inputs.from_database(conn, through, assumed=assumed)
        print(json.dumps({"step": "database alone inputs", "ms": round((time.perf_counter() - t) * 1000)}))
        summary(alone, "database alone")
        try:
            for label in ("archive prefix (cold)", "archive prefix (cached)"):
                if label.endswith("(cold)"):
                    ws._CACHE.clear()
                t = time.perf_counter()
                pre = ws.load_prefix(cfg["manifest"], cfg["zip_dir"])
                print(json.dumps({"step": label, "ms": round((time.perf_counter() - t) * 1000),
                                  "sessions": len(pre.sessions), "rows": len(pre.rows)}))
            t = time.perf_counter()
            m, report = ws.inputs(conn, through, assumed=assumed, cfg=cfg)
            print(json.dumps({"step": "join + inputs (prefix cached)", "ms": round((time.perf_counter() - t) * 1000),
                              **report}))
        except ws.Unavailable as exc:
            print(f"WARM-START UNAVAILABLE: {exc}")
            return 2
        row = summary(m, "with warm-start")
    if row["paired"] == 0:
        print("EMPTY MAP: the producer would refuse to publish it")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
