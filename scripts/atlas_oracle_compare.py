"""Compare the Forward Atlas candidate with an independent aggregate reference (read-only; writes nothing).

The reference ("oracle") is an aggregate-only file produced outside this repository, with its receipt. It is a
test oracle only: this script never copies it into the app, the payload or the repository, and the app never
falls back to it. Keep both files in a private folder outside the repository.

What is compared, for every date that both sides cover (others are listed as not compared, never as passed):
  daily      eligible, L known, R known, paired, sectors plotted, stage counts
  per sector eligible, L known, R known, paired, stage counts, plottable,
             R median (x, H40 supported) and L median (y, H20 known), each over its own non-null stocks,
             and the missing reasons implied by a null median
Stage names: leadership_both_positive = L+ and R+, emerging = R+ only, leader_only = L+ only, neither = both
known and neither positive, unknown = either gate unknown. Stages use the gates, never the sign of a score.

Candidate inputs (choose one):
  --c05-dir DIR        the accepted C05 package folder (accepted_math_inputs.npz); full precision
  --db FILE --through YYYY-MM-DD [--assume-current-reference] [--warmstart]
                       an immutable COPY of the app database, opened read-only; never the live file.
                       --warmstart joins the frozen archive prefix exactly as the producer does
  --payload FILE       a published /api/rotation/atlas body (rounded to 6 digits, so medians use --tol 5e-7)

Exit code 0: every overlapping value matches. 1: a mismatch. 2: bad input (hash, file, no overlap).

Example (PC, from the MarketPulse project root, files kept outside the repository):
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_oracle_compare.py ^
      --evidence <private>\\atlas_sector_evidence.json --receipt <private>\\verification_receipt.json ^
      --db <immutable copy>.duckdb --through 2026-12-11 --assume-current-reference --warmstart
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

STAGE = {"lead": "leadership_both_positive", "emer": "emerging", "frag": "leader_only", "none": "neither",
         "unk": "unknown"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def candidate(args):
    from market_pulse.intelligence import atlas
    if args.payload:
        return json.loads(Path(args.payload).read_text(encoding="utf-8")), "published payload (6 digits)"
    if args.c05_dir:
        import numpy as np
        z = np.load(Path(args.c05_dir) / "accepted_math_inputs.npz", allow_pickle=False)
        m = atlas.from_arrays(z["sessions"], z["symbols"], z["returns"], z["eligible"], z["sector_codes"],
                              z["sector_ids"], z["industry_codes"], z["industry_ids"], z["provenance"],
                              source="c05-accepted-math-inputs")
        return atlas.build(m, digits=None), "C05 accepted inputs (full precision)"
    import duckdb
    from datetime import date
    from market_pulse.intelligence import atlas_inputs, membership_history
    db = Path(args.db)
    if not db.is_file():
        raise FileNotFoundError(db)
    assumed = (membership_history.runtime_observation(lambda: datetime.now(timezone.utc))
               if args.assume_current_reference else None)
    from market_pulse.storage import research
    with research.connect(db) as conn:
        if args.warmstart:
            from market_pulse.intelligence import atlas_warmstart
            m, report = atlas_warmstart.inputs(conn, date.fromisoformat(args.through), assumed=assumed)
            print("warm-start", json.dumps(report))
        else:
            m = atlas_inputs.from_database(conn, date.fromisoformat(args.through), assumed=assumed)
    return atlas.build(m, digits=None), f"database copy read-only through {args.through} ({m.source})"


def close(a, b, tol):
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a, b, rel_tol=tol, abs_tol=tol)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--evidence", required=True, type=Path)
    ap.add_argument("--receipt", required=True, type=Path)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--c05-dir")
    src.add_argument("--db")
    src.add_argument("--payload")
    ap.add_argument("--through")
    ap.add_argument("--assume-current-reference", action="store_true")
    ap.add_argument("--warmstart", action="store_true",
                    help="with --db: join the frozen archive warm-start (config/atlas.json) as the producer does")
    ap.add_argument("--tol", type=float, default=None, help="median tolerance (default 1e-12; 5e-7 for --payload)")
    args = ap.parse_args(argv)
    if args.db and not args.through:
        ap.error("--db needs --through")
    tol = args.tol if args.tol is not None else (5e-7 if args.payload else 1e-12)

    for p in (args.evidence, args.receipt):
        if ROOT in p.resolve().parents:
            print(f"REFUSED: {p.name} is inside the repository; keep oracle files outside it")
            return 2
    receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
    ev_sha = sha256(args.evidence)
    print("evidence sha256", ev_sha, "receipt says", receipt.get("evidence_sha256"))
    if ev_sha != receipt.get("evidence_sha256"):
        print("FAIL: evidence file does not match its receipt")
        return 2
    oracle = json.loads(args.evidence.read_text(encoding="utf-8"))

    pay, how = candidate(args)
    print("candidate:", how)
    print("candidate model", pay["model"]["version"][:16], "gates", pay["model"]["gates"]["commit"][:12],
          "source", pay["source"]["fingerprint"][:16], pay["source"]["first"], "to", pay["source"]["last"])
    print("oracle    rulebook", receipt.get("inputs", {}).get("reference_rulebook_revision", "?")[:12],
          "source", oracle.get("source_fingerprint_sha256", "?")[:16], "status:", receipt.get("status"))

    idx = {f["session"]: k for k, f in enumerate(pay["freezes"])}
    names = {s["id"]: s["name"] for s in pay["sectors"]}
    bad, compared, skipped = [], 0, []

    def check(where, what, mine, theirs, num=False):
        ok = close(mine, theirs, tol) if num else mine == theirs
        if not ok:
            bad.append(f"{where} {what}: candidate {mine!r} reference {theirs!r}")

    for day in oracle["ten_daily_observations"]:
        s = day["session"]
        if s not in idx:
            skipped.append(f"{s} ({day.get('source')})")
            continue
        k, compared = idx[s], compared + 1
        f = pay["freezes"][k]
        pts = {g: v[k] for g, v in pay["sector_points"].items()}
        tot = lambda key: sum(p[key] for p in pts.values())
        mix = {STAGE[q]: sum(p["mix"][q] for p in pts.values()) for q in STAGE}
        plotted = sum(p["L"] is not None and p["R"] is not None for p in pts.values())
        print(f"{s}  candidate {f['evidence']}/reference {f['reference']}  |  oracle {day.get('context')}: "
              f"{day.get('source')}  |  elig {tot('elig')} L {tot('lk')} R {tot('rk')} paired {tot('pk')} "
              f"plotted {plotted}  {mix}")
        for key, theirs in (("elig", day["eligible"]), ("lk", day["l_known"]), ("rk", day["r_known"]),
                            ("pk", day["paired"])):
            check(s, key, tot(key), theirs)
        check(s, "plotted", plotted, day["plotted"])
        check(s, "stages", mix, day["stage_counts"])
        seen = set()
        for sec in day["sectors"]:
            g, seen = sec["sector_id"], seen | {sec["sector_id"]}
            p = pts.get(g)
            w = f"{s} {sec.get('sector', g)}"
            if p is None:
                if sec["eligible"]:
                    bad.append(f"{w}: missing in candidate")
                continue
            for key, theirs in (("elig", sec["eligible"]), ("lk", sec["l_known"]), ("rk", sec["r_known"]),
                                ("pk", sec["paired"])):
                check(w, key, p[key], theirs)
            check(w, "stages", {STAGE[q]: p["mix"][q] for q in STAGE}, sec["stage_counts"])
            check(w, "R median (x)", p["R"], sec["x_h40_supported_median"], num=True)
            check(w, "L median (y)", p["L"], sec["y_h20_known_median"], num=True)
            check(w, "plottable", p["L"] is not None and p["R"] is not None, sec["plottable"])
            implied = sorted(([] if p["R"] is not None else ["no_supported_R"])
                             + ([] if p["L"] is not None else ["no_qualified_L"]))
            check(w, "missing reasons", implied, sorted(sec.get("missing_reasons", [])))
        for g, p in pts.items():
            if g not in seen and p["elig"]:
                bad.append(f"{s} {names.get(g, g)}: in candidate ({p['elig']} eligible) but not in reference")

    print()
    print("dates compared", compared, "| not compared (no candidate inputs for them):", ", ".join(skipped) or "none")
    if not compared:
        print("FAIL: no overlapping dates")
        return 2
    if bad:
        print(f"MISMATCHES {len(bad)}")
        for b in bad[:200]:
            print(" ", b)
        return 1
    print(f"PASS: every overlapping count, stage, null and per-axis median matches (median tolerance {tol:g}).")
    print("Retrospective comparison only: not a historical decision, coverage or market-open claim.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
