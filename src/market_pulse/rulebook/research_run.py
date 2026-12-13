"""One qualified historical research run on the research database (research only; never read by `live/`).

Everything comes from ONE point-in-time panel, so the C05 cells, the gap-risk study and the replay with its
evaluation all describe exactly the same inputs, and the run manifest names them:

  engine_version      order_sheet.engine_version() (every live number and gate semantic)
  source_digest       reconcile.source_digest: the database rows, recomputable by any implementation
  input_fingerprint   reconcile.input_fingerprint: the panel this engine built from them
  gap_input           live.sizing.gap_input_audit: qualified one-session gaps and why the rest are unknown
  acceptance          the corpus-acceptance record supplied with --acceptance (path and sha256), or none
  f20                 f20.F20Input.report(): the qualified F20 gaps the study consumes, with their sources, reason
                      counters, missing evidence and the pre-overlay gap/1 comparison (the corpus is never substituted)

A run is "qualified" only when the independent F20 gaps (dated eligibility and a declared history start) have all
their evidence and match the gap/1 corpus before any overlay; every other run is labelled "unqualified" and can be
used to check that the pipeline works, never as evidence. Nothing here signs off C05, freezes UP-1 or promotes a
feature: those stay gated.

Outputs (in --out): manifest.json, cells_ours.csv (+ manifest), gap_study.json, replay.json (stats, evaluation,
biases), equity.csv.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from . import calendar, f20, gap_study, kernels, pit, reconcile, replay, universe as U
from .evaluation import evaluate
from .live import order_sheet, sizing as SZ, tide


def run(con, as_of: dt.date, sessions: int = 1500, *, out: Path, first: dt.date | None = None,
        capital: float = 1_000_000.0, acceptance: Path | None = None, members=None, classification=None,
        step: int = 1, actions=None, gap1: Path | None = None, eligibility=None,
        history_start: dt.date | None = None) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    panel = pit.load(con, as_of, sessions)
    applied = None
    if actions is not None:
        panel, applied = pit.apply_actions(panel, actions)    # returns and factors, once; raw prices unchanged
    ref = kernels.assumed_reference(panel, members=members, classification=classification)
    restrict = U.restrict_from_db(con, panel.sessions, unknown="allow")
    inp = replay.prepare(panel, ref, restrict, actions=actions)

    if (eligibility is None) != (history_start is None):
        raise ValueError("the qualified F20 input needs both dated eligibility and a declared history start")
    if acceptance is not None and eligibility is None:
        raise ValueError("a corpus comparison needs the qualified F20 input (dated eligibility and history start)")
    qual, gap_input, missing = None, inp.gaps, []
    if eligibility is not None:
        q = f20.build(panel, calendar.load(con, as_of).sessions, eligibility, f20.Context(history_start), actions)
        missing = f20.missing_inputs(q, eligibility, actions)
        gap_input = q.matrix()                             # the study's own qualified gaps; never the corpus
        qual = {**q.report(), "missing_inputs": missing}
    acc, g1, chk = None, None, None
    if acceptance is not None:
        if gap1 is None:
            raise ValueError("a corpus-acceptance record needs its corpus (gap1) to be checked")
        data = Path(acceptance).read_bytes()
        acc = {"file": Path(acceptance).name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        (out / "acceptance_record.json").write_bytes(data)
        g1 = gap_study.load_gap1(gap1, acceptance)          # fails closed on a corpus that does not match its record
        cmp_ = f20.compare(q, panel, g1)                    # before any overlay; nothing substituted
        chk = cmp_["check"]
        qual["gap1"] = {**{k: g1[k] for k in ("source", "verified")}, **cmp_}
    if eligibility is None:
        status = "unqualified: legacy gap kernel, no qualified F20 input"
    elif missing:
        status = "unqualified: the F20 input is missing evidence"
    elif acc is None:
        status = "unqualified: F20 gaps without a corpus acceptance record"
    elif chk["passed"]:
        status = "qualified: independent F20 gaps match the gap/1 corpus before any overlay"
    else:
        status = "unqualified: F20 gaps do not match the gap/1 corpus"
    manifest = {
        "status": status,
        "as_of": as_of.isoformat(), "first_session": panel.sessions[0].isoformat(),
        "last_session": panel.sessions[-1].isoformat(), "sessions": panel.T, "securities": panel.N,
        "engine_version": order_sheet.engine_version(),
        "source_digest": reconcile.source_digest(con, panel.sessions[0], panel.sessions[-1]),
        "input_fingerprint": reconcile.input_fingerprint(panel, ref),
        "gap_input": SZ.gap_input_audit(panel, actions),
        "corporate_actions": applied if applied is not None else
        "none: share resets the source left unrebased read as raw returns",
        "acceptance": acc,
        "f20": qual,
        "gap1": None if g1 is None else {**{k: g1[k] for k in ("source", "verified")}, "check": chk},
        "gated": "C05 sign-off, UP-1 freeze, UP-2 and feature promotion are not decided by this run",
    }

    first = first or panel.sessions[0]
    rows = [t for t, d in enumerate(panel.sessions) if d >= first]
    cells = reconcile.write_cells(reconcile.cells(inp, rows), out / "cells_ours.csv",
                                  source_fingerprint=manifest["input_fingerprint"])
    manifest["c05_cells"] = {"rows": cells["rows"], "sha256": cells["sha256"]}

    idx = gap_study.index_returns(panel, tide.INDEX if tide.INDEX in panel.index_close else None)
    if missing or (chk is not None and not chk["passed"]):
        gaps = {"status": "not run: the F20 input is missing evidence or does not match the gap/1 corpus",
                "check": chk, "missing_inputs": missing}
    else:
        gaps = gap_study.study(gap_input, idx, step=step)
        gaps["status"] = status
    gaps["gap_input"] = manifest["gap_input"]
    (out / "gap_study.json").write_text(json.dumps(gaps, indent=2), encoding="utf-8")

    res = replay.walk(inp, capital)
    rep = {"stats": res.stats, "evaluation": evaluate(res, capital), "biases": res.biases}
    (out / "replay.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    with (out / "equity.csv").open("w") as fh:
        fh.write("session,equity,exposure,allowed,binding\n")
        for d, e, x, al, b in zip(res.sessions, res.equity, res.exposure, res.allowed, res.binding):
            fh.write(f"{d.isoformat()},{e:.2f},{x:.6f},{al:.6f},{b}\n")
    manifest["outputs"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in sorted(out.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return {"manifest": manifest, "gap_study": gaps, "replay": rep}


def main(argv=None):
    import argparse

    import duckdb
    ap = argparse.ArgumentParser(description="One qualified historical research run (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--first", type=dt.date.fromisoformat, help="first session of the C05 cells (default: panel start)")
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--acceptance", help="the corpus-acceptance record (gap_corpus_acceptance.json)")
    ap.add_argument("--gap1", help="its MarketPulse.gap/1 corpus (gap_comparison.csv or .csv.gz)")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--out", default="runtime/rulebook/research_run")
    ap.add_argument("--actions", help="audited corporate-action register JSON (intelligence.corporate_actions, "
                                      "or the archived C05 action_evidence.json)")
    gap_study.add_f20_arguments(ap)
    a = ap.parse_args(argv)
    elig = gap_study.f20_eligibility(ap, a)
    con = duckdb.connect(a.db, read_only=True)
    actions = None
    if a.actions:
        from .gap_study import load_actions
        actions = load_actions(a.actions)
    r = run(con, a.as_of, a.sessions, out=Path(a.out), first=a.first, capital=a.capital,
            acceptance=Path(a.acceptance) if a.acceptance else None, step=a.step, actions=actions,
            gap1=Path(a.gap1) if a.gap1 else None, eligibility=elig, history_start=a.history_start)
    m = r["manifest"]
    print(json.dumps({k: m[k] for k in ("status", "engine_version", "input_fingerprint", "c05_cells")}, indent=2))
    print("source digest:", m["source_digest"]["sha256"])


if __name__ == "__main__":
    main()
