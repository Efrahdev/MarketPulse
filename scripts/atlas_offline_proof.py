"""Forward Atlas offline precompute: FIXTURE-ONLY engineering invocation (draft PR 29). Not an operational trigger.

It never touches the operating app: no live database (data/database/ is refused), no collector, no connection to
the running server, no schedule, no config change. Output goes to a folder you name OUTSIDE the repository.

  synthetic   deterministic synthetic panel (no private data): publish one view, then verify it with a separate
              Consumer whose expected pins are recomputed from a freshly built panel, not read from the view.
  fixture     an immutable COPY of the app database plus the frozen warm-start archive (config/atlas.json), opened
              read-only: publish one view. The manifest must hash to --manifest-sha256 or nothing is read.
  verify      recompute the expected pins from the same immutable inputs in a new process (input reads only, no
              kernels) and check the published view through the detached Consumer (GET / status / readiness).
              With --publication-id N (the id the fixture run printed) and --pin-out FILE it also writes the
              trusted daily pin the app's Atlas route needs (atlas_route.py): the recomputed pins plus N, never
              values read from the view. Write it AFTER the app has published the day's daily data: a pin older
              than the current daily publication is never admitted.

Exit codes: 0 ok, 1 refused or failed, 2 bad arguments or a guard tripped.

Example (PC, project root; <private> folders are outside the repository):
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_offline_proof.py fixture --db <immutable copy>.duckdb ^
      --through 2026-12-11 --assume-current-reference ^
      --manifest-sha256 54e30bba5decc4f18ab9d4ea6c14b256aac04815de4ea0e48f37ba76b757ae78 --out <private>\\atlas_view
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_offline_proof.py verify --db <immutable copy>.duckdb ^
      --through 2026-12-11 --assume-current-reference ^
      --manifest-sha256 54e30bba5decc4f18ab9d4ea6c14b256aac04815de4ea0e48f37ba76b757ae78 --out <private>\\atlas_view ^
      --publication-id <id printed by fixture> --pin-out <private>\\atlas_pin.json
  then compare the served body with the independent anchors (tolerance 5e-7 on the 6-digit wire):
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_oracle_compare.py --evidence <private>\\atlas_sector_evidence.json ^
      --receipt <private>\\verification_receipt.json --payload <private>\\atlas_view\\views\\<id>-<sha12>\\body.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
LIVE_DB_DIR = ROOT / "data" / "database"


def synthetic_inputs(T=230, N=48, seed=7):
    """The same deterministic panel as tests/test_atlas.py: 4 sectors x 2 industries, no real data."""
    import numpy as np
    from market_pulse.intelligence import atlas
    rng = np.random.default_rng(seed)
    days, d = [], date(2026, 1, 1)
    while len(days) < T:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    sec_idx = np.arange(N) % 4
    ind_idx = (np.arange(N) // 4) % 2 + 2 * sec_idx
    market = rng.normal(0.0004, 0.011, T)
    sector = rng.normal(0, 0.007, (T, 4))
    drift = rng.normal(0, 0.0008, N)
    ret = market[:, None] * rng.uniform(0.6, 1.4, N) + sector[:, sec_idx] + drift + rng.normal(0, 0.013, (T, N))
    eligible = np.ones((T, N), bool)
    eligible[:5] = False
    eligible[-3:, 0] = False
    sectors = [f"sector:s{g}" for g in range(4)]
    industries = [f"industry:i{g}" for g in range(8)]
    return atlas.from_arrays(days, [f"S{j:02d}" for j in range(N)], ret, eligible,
                             np.broadcast_to(sec_idx, (T, N)), sectors, np.broadcast_to(ind_idx, (T, N)), industries,
                             ["assumed"] * T, {s: s.split(":")[1].upper() for s in sectors}, source="synthetic")


def synthetic_evidence(m):
    from market_pulse.intelligence import atlas_offline as off
    pins = {"math": off.math_pins(m), "warmstart": None}
    return pins, off.evidence_quality(m, None), off.target_of(m)


def guard_paths(args):
    out = Path(args.out).resolve()
    if ROOT == out or ROOT in out.parents:
        return f"--out {out.name} is inside the repository; views stay outside it"
    if getattr(args, "db", None):
        db = Path(args.db).resolve()
        if LIVE_DB_DIR == db.parent or LIVE_DB_DIR in db.parents:
            return "--db is in data/database (the operating database); use an immutable copy elsewhere"
        if ROOT in db.parents:
            return "--db is inside the repository; use an immutable copy outside it"
        if not db.is_file():
            return f"--db {db.name} does not exist"
    return None


def fixture_inputs(args):
    """Read-only: the immutable copy and the frozen archive. Returns (m, pins, evidence, target, stamp)."""
    import duckdb
    from market_pulse.intelligence import atlas_offline as off, atlas_warmstart, membership_history
    cfg = atlas_warmstart.config()
    if cfg is None:
        raise SystemExit("REFUSED: config/atlas.json has no warm-start; the fixture needs the frozen archive")
    manifest = Path(cfg["manifest"])
    got = off.file_sha256(manifest)
    if got != args.manifest_sha256:
        raise SystemExit(f"REFUSED: warm-start manifest sha256 {got} is not the pinned {args.manifest_sha256}")
    db = Path(args.db).resolve()
    assumed = (membership_history.runtime_observation(lambda: datetime.now(timezone.utc))
               if args.assume_current_reference else None)
    session = date.fromisoformat(args.through)
    with duckdb.connect(str(db), read_only=True) as conn:
        ev = atlas_warmstart.snapshot(conn, session, assumed=assumed)
    m, report = atlas_warmstart.inputs_from(ev)          # no database handle from here on
    pre = atlas_warmstart.load_prefix(cfg["manifest"], cfg["zip_dir"])
    pins = {"math": off.math_pins(m), "warmstart": off.warmstart_pins(ev.tail, pre, ev.register, db)}

    def stamp():
        return (off.file_sha256(db), off.file_sha256(manifest), off.file_sha256(ev.register, text=True))
    return m, pins, off.evidence_quality(m, report), off.target_of(m), stamp


def expected_pins(m, pins, target, evidence):
    from market_pulse.intelligence import atlas, atlas_offline as off
    return {"contract": atlas.CONTRACT, "producer": off.PRODUCER, "model_version": atlas.code_version(),
            "source_fingerprint": m.fingerprint, "inputs_digest": off.inputs_digest(pins), "target": target,
            "evidence": evidence}


def write_pin(path, expected, publication_id, sha256=None):
    """The trusted daily pin: recomputed expected pins plus the publication id the producer reported. Atomic."""
    from market_pulse.intelligence import atlas_route
    pin = {"kind": atlas_route.PIN_KIND, **expected, "publication_id": publication_id,
           "label": "Engineering fixture pin: retrospective, reference assumed where provenance says so; "
                    "not dated observations and not an operational pin.",
           "written_at": datetime.now(timezone.utc).isoformat()}
    if sha256:
        pin["sha256"] = sha256
    atlas_route.check_pin(pin)
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(pin, sort_keys=True, indent=1), encoding="utf-8")
    import os
    os.replace(tmp, path)
    print("pin written:", path.name, "publication", publication_id)


def report_consumer(out, expected, extra_fp=None):
    from market_pulse.intelligence import atlas_view
    if extra_fp and extra_fp != expected["source_fingerprint"]:
        print("REFUSED: recomputed source fingerprint differs from --expect-source-fingerprint")
        return 1
    c = atlas_view.Consumer(out, expected)
    code, body = c.serve()
    ready = c.readiness()
    print("GET", code, f"{len(body)} bytes" if code == 200 else json.dumps(body["atlas"]))
    print("readiness", json.dumps(ready, sort_keys=True))
    if code == 200:
        P = json.loads(body)
        same = (ready["publication_id"] == P["publication"]["id"] and ready["published_at"] == P["published_at"]
                and ready["model_version"] == P["model"]["version"] and ready["bytes"] == len(body)
                and ready["source_fingerprint"] == P["source"]["fingerprint"])
        print("body/readiness identity agree:", same)
        print("freezes", P["freezes"][0]["session"], "..", P["freezes"][-1]["session"],
              "sectors", len(P["sectors"]))
        return 0 if same else 1
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synthetic")
    s.add_argument("--out", required=True)
    s.add_argument("--pin-out", help="also write a pin for the synthetic view (engineering smoke tests only)")
    for name in ("fixture", "verify"):
        f = sub.add_parser(name)
        f.add_argument("--db", required=True)
        f.add_argument("--through", required=True)
        f.add_argument("--manifest-sha256", required=True)
        f.add_argument("--assume-current-reference", action="store_true")
        f.add_argument("--out", required=True)
        if name == "verify":
            f.add_argument("--expect-source-fingerprint", help="an independent fingerprint to require as well")
            f.add_argument("--publication-id", type=int, help="the id the fixture run printed (for --pin-out)")
            f.add_argument("--sha256", help="optional: the body sha256 the fixture run printed (for --pin-out)")
            f.add_argument("--pin-out", help="write the trusted daily pin here (outside the repository)")
    args = ap.parse_args(argv)
    pin_out = getattr(args, "pin_out", None)
    if pin_out and (ROOT == Path(pin_out).resolve().parent or ROOT in Path(pin_out).resolve().parents):
        print("REFUSED: --pin-out is inside the repository; pins stay outside it")
        return 2
    bad = guard_paths(args)
    if bad:
        print("REFUSED:", bad)
        return 2
    from market_pulse.intelligence import atlas_inputs, atlas_offline as off

    if args.cmd == "synthetic":
        m = synthetic_inputs()
        pins, evidence, target = synthetic_evidence(m)
        try:
            out = off.publish(m, root=args.out, pins=pins, evidence=evidence, target=target,
                              current_target=lambda: target, effective=atlas_inputs.effective_time)
        except off.Failed as exc:
            print("FAILED:", exc)
            return 1
        print("publish", json.dumps(out, sort_keys=True))
        fresh = synthetic_inputs()                      # expected pins from a new panel, not from the view
        p2, e2, t2 = synthetic_evidence(fresh)
        exp = expected_pins(fresh, p2, t2, e2)
        rc = report_consumer(args.out, exp)
        if rc == 0 and args.pin_out:
            write_pin(args.pin_out, exp, out["publication_id"])
        return rc

    try:
        m, pins, evidence, target, stamp = fixture_inputs(args)
    except Exception as exc:                            # an unavailable warm-start or fixture: nothing published
        print("FAILED:", type(exc).__name__, exc)
        return 1
    if args.cmd == "fixture":
        before = stamp()
        try:
            out = off.publish(m, root=args.out, pins=pins, evidence=evidence, target=target,
                              current_target=lambda: target if stamp() == before else {"changed": True},
                              effective=atlas_inputs.effective_time)
        except off.Failed as exc:
            print("FAILED:", exc)
            return 1
        print("publish", json.dumps(out, sort_keys=True))
        return 0
    exp = expected_pins(m, pins, target, evidence)
    if args.pin_out:
        if not args.publication_id:
            print("REFUSED: --pin-out needs --publication-id (the id the fixture run printed)")
            return 2
        exp = {**exp, "min_publication_id": args.publication_id, **({"sha256": args.sha256} if args.sha256 else {})}
    rc = report_consumer(args.out, exp, args.expect_source_fingerprint)
    if rc != 0 or not args.pin_out:
        return rc
    from market_pulse.intelligence import atlas_view
    got = atlas_view.Consumer(args.out, exp).readiness()
    if got["publication_id"] != args.publication_id:
        print(f"REFUSED: the view serves publication {got['publication_id']}, not {args.publication_id}; no pin written")
        return 1
    clean = {k: v for k, v in exp.items() if k not in ("min_publication_id", "sha256")}
    write_pin(args.pin_out, clean, args.publication_id, args.sha256)
    return 0


if __name__ == "__main__":
    sys.exit(main())
