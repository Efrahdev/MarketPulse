"""One qualified historical research run on the research database (research only; never read by `live/`).

Everything comes from ONE point-in-time panel, so the C05 cells, the gap-risk study and the replay with its
evaluation all describe exactly the same inputs, and the run manifest names them:

  engine_version      order_sheet.engine_version() (every live number and gate semantic)
  source_digest       reconcile.source_digest: the database rows, recomputable by any implementation
  input_fingerprint   reconcile.input_fingerprint: the panel this engine built from them
  gap_input_consumed  receipt (kind, version, fingerprint, SHA-256) of the gap matrix the study and the replay's
                      held sizing, entry limits and challenger sizing all read; also in gap_study.json, replay.json
  legacy_gap_audit    live.sizing.gap_input_audit: the legacy kernel's counts, for comparison only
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

from . import f20, gap_study, kernels, pit, reconcile, replay, universe as U
from .evaluation import evaluate
from .live import order_sheet, sizing as SZ, tide


OUTPUTS = ("manifest.json", "gap_study.json", "replay.json", "equity.csv", "cells_ours.csv", "acceptance_record.json")


def run(con, as_of: dt.date, sessions: int = 1500, *, out: Path, first: dt.date | None = None,
        capital: float = 1_000_000.0, acceptance: Path | None = None, members=None, classification=None,
        step: int = 1, actions=None, gap1: Path | None = None, eligibility=None,
        history_start: dt.date | None = None, min_history: int | None = None) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # this run's own files go first: a run that raises or is refused can never leave an earlier run's equity,
    # replay or manifest looking like its own output
    gap_study.clear_outputs(*(out / n for n in OUTPUTS))
    panel = pit.load(con, as_of, sessions)
    applied = None
    if actions is not None:
        panel, applied = pit.apply_actions(panel, actions)    # returns and factors, once; raw prices unchanged
    ref = kernels.assumed_reference(panel, members=members, classification=classification)
    restrict = U.restrict_from_db(con, panel.sessions, unknown="allow")

    if (eligibility is None) != (history_start is None):
        raise ValueError("the qualified F20 input needs both dated eligibility and a declared history start")
    if acceptance is not None and eligibility is None:
        raise ValueError("a corpus comparison needs the qualified F20 input (dated eligibility and history start)")
    if acceptance is not None and gap1 is None:
        raise ValueError("a corpus-acceptance record needs its corpus (gap1) to be checked")
    acc, g1, qual, binding = None, None, None, None
    if acceptance is not None:
        data = Path(acceptance).read_bytes()
        acc = {"file": Path(acceptance).name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        (out / "acceptance_record.json").write_bytes(data)
        g1 = gap_study.load_gap1(gap1, acceptance)          # fails closed on a corpus that does not match its record
    if eligibility is not None:
        # one validated F20 input for the gap study AND every replay consumer; the corpus is compared, never used
        _q, binding, qual = f20.qualify(con, panel, eligibility, history_start, actions, g1, min_history)
    chk = None if qual is None or "gap1" not in qual else qual["gap1"]["check"]
    if eligibility is None:
        status = "unqualified: legacy gap kernel, no qualified F20 input"
    elif binding is None:
        status = f"not qualified: the F20 input was refused ({qual['binding']['refused']})"
    elif acc is None:
        status = "unqualified: F20 gaps without a corpus acceptance record"
    else:
        status = "qualified: independent F20 gaps match the gap/1 corpus before any overlay"
    inp = replay.prepare(panel, ref, restrict, actions=actions, qualified=binding)
    consumed = None if eligibility is not None and binding is None else inp.gap_source
    manifest = {
        "status": status,
        "as_of": as_of.isoformat(), "first_session": panel.sessions[0].isoformat(),
        "last_session": panel.sessions[-1].isoformat(), "sessions": panel.T, "securities": panel.N,
        "engine_version": order_sheet.engine_version(),
        "source_digest": reconcile.source_digest(con, panel.sessions[0], panel.sessions[-1]),
        "input_fingerprint": reconcile.input_fingerprint(panel, ref),
        "gap_input_consumed": consumed,
        "legacy_gap_audit": SZ.gap_input_audit(panel, actions),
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

    refused = eligibility is not None and binding is None
    if refused:                                  # fail closed: no study, no portfolio outcome, no legacy fallback
        why = f"not run: {status}"
        gaps = {"status": why, "gap_input_consumed": None, "f20": qual}
        rep = {"status": why, "gap_input_consumed": None}
    else:
        idx = gap_study.index_returns(panel, tide.INDEX if tide.INDEX in panel.index_close else None)
        gaps = gap_study.study(inp.gaps, idx, step=step)    # the same array every replay consumer reads
        gaps["status"] = status
        gaps["gap_input_consumed"] = consumed
        res = replay.walk(inp, capital)
        rep = {"status": status, "gap_input_consumed": consumed, "stats": res.stats,
               "evaluation": evaluate(res, capital), "biases": res.biases}
        with (out / "equity.csv").open("w") as fh:
            fh.write("session,equity,exposure,allowed,binding\n")
            for d, e, x, al, b in zip(res.sessions, res.equity, res.exposure, res.allowed, res.binding):
                fh.write(f"{d.isoformat()},{e:.2f},{x:.6f},{al:.6f},{b}\n")
    (out / "gap_study.json").write_text(json.dumps(gaps, indent=2, default=str), encoding="utf-8")
    (out / "replay.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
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
    # this command's own earlier outputs go before any check that can stop it (inconsistent F20 arguments, an
    # unreadable actions file), so an early stop never leaves an earlier success beside it; nothing else is touched
    gap_study.clear_outputs(*(Path(a.out) / n for n in OUTPUTS))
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
