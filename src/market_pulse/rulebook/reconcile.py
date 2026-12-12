"""Cell-by-cell reconciliation of H20 and H40 against an accepted panel (G3; thesis C05).

Matching the eight category totals is necessary and not sufficient: two engines can swap the classes of two stocks
and still agree on every total. This module therefore compares every stock-session cell:

  * the cell's identity (session, security id, the symbol traded that day) and the benchmark identities behind it
    (sector, industry, the peer cohort's size);
  * eligibility and the unknown or ineligible reason;
  * the H20 numbers (robust score, peer midrank, cohort size, qualified daily scale, absolute and peer 20-session
    logs) and the L state;
  * the H40 numbers (supported score, diagnostic, completed episodes, positive episodes, expected-loss days, the
    market and peer slopes of the prior-90 fit), the window status and the R state;
  * the C05 category.

`cells` turns a replay's inputs into one row per cell; `write_cells` stores them as CSV with a manifest (row
count, columns, the data fingerprint given, the sha256 of the file). `compare` reads two such tables and returns a
machine-readable discrepancy register: one entry per differing field of a cell, or per cell present on one side
only. Every entry is unexplained until an explanation is supplied (`explain`), and the reconciliation passes only
when no entry is left unexplained. The category totals are reported beside it (lanes.reconcile), never instead.

The accepted Phase 5 panel and its column names are on Arhaan's PC (branch quant/phase-01-foundation) and in
Codex's frozen database; neither is available in the cloud. `compare` therefore takes a column map: until the real
schema is read, the accepted file is assumed to use these column names. Research only: nothing here is read by
`live/`.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from .live import lanes as LN

KEY = ("session", "security_id")
IDENTITY = ("symbol", "sector", "industry")
STATES = ("eligible", "l_state", "l_reason", "r_state", "r_reason", "r_status", "category")
NUMBERS = ("l_score", "l_percentile", "l_population", "l_daily_scale", "l_absolute_log", "l_peer_log",
           "r_score", "r_diagnostic", "r_episodes", "r_positive_episodes", "r_loss_days", "r_beta_market",
           "r_beta_peer")
COLUMNS = KEY + IDENTITY + STATES + NUMBERS
ABS_TOL, REL_TOL = 1e-9, 1e-9      # the same kernels on the same data should agree to rounding


def cells(inp, rows=None) -> list[dict]:
    """One dict per stock-session cell of a `replay.Inputs` (rows: the panel rows to include, default all)."""
    p, L, R = inp.panel, inp.lead, inp.res
    eligible = np.asarray(inp.run.eligible, dtype=bool)
    rows = range(p.T) if rows is None else rows
    out = []
    for t in rows:
        day = p.sessions[t].isoformat()
        for j, sid in enumerate(p.ids):
            out.append({
                "session": day, "security_id": str(sid), "symbol": _text(p.symbol[t, j]),
                "sector": _text(inp.sector[t, j]), "industry": _text(inp.industry[t, j]),
                "eligible": "true" if eligible[t, j] else "false",
                "l_state": _text(L.state[t, j]), "l_reason": _text(L.reason[t, j]),
                "r_state": _text(R.state[t, j]), "r_reason": _text(R.reason[t, j]),
                "r_status": _text(R.status[t, j]), "category": _text(inp.lanes.category[t, j]),
                "l_score": L.score[t, j], "l_percentile": L.percentile[t, j], "l_population": L.population[t, j],
                "l_daily_scale": L.daily_scale[t, j], "l_absolute_log": L.absolute_log[t, j],
                "l_peer_log": L.peer_log[t, j],
                "r_score": R.score[t, j], "r_diagnostic": R.diagnostic[t, j], "r_episodes": R.episodes[t, j],
                "r_positive_episodes": R.positive_episodes[t, j], "r_loss_days": R.loss_days[t, j],
                "r_beta_market": R.beta_market[t, j], "r_beta_peer": R.beta_peer[t, j]})
    return out


def _text(v) -> str:
    return "" if v is None else str(v)


def _num(v) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    return "" if not math.isfinite(x) else repr(x)


def write_cells(rows: list[dict], path: Path, *, source_fingerprint: str = "unknown") -> dict:
    """Write the cells as CSV (numbers in full precision, unknown as empty) and a manifest beside it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([_num(r[c]) if c in NUMBERS else _text(r[c]) for c in COLUMNS])
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"file": path.name, "sha256": digest, "rows": len(rows), "columns": list(COLUMNS),
                "sessions": len({r["session"] for r in rows}), "stocks": len({r["security_id"] for r in rows}),
                "source_fingerprint": source_fingerprint, "category_totals": _totals(rows)}
    (path.parent / (path.name + ".manifest.json")).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def read_cells(path: Path, columns: dict | None = None) -> dict:
    """{(session, security_id): row} from a CSV; `columns` maps our names to the file's (default: the same)."""
    columns = columns or {}
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        out = {}
        for raw in rd:
            row = {c: raw.get(columns.get(c, c), None) for c in COLUMNS}
            key = (row["session"], row["security_id"])
            if key in out:
                raise ValueError(f"{path}: the cell {key} appears twice")
            out[key] = row
    return out


def _totals(rows) -> dict:
    found = dict.fromkeys(LN.CATEGORIES, 0)
    for r in (rows.values() if isinstance(rows, dict) else rows):
        c = r.get("category") or "otherwise_unavailable"
        if c in found:
            found[c] += 1
    return found


def _same_number(a, b) -> tuple[bool, float | None]:
    fa, fb = _as_float(a), _as_float(b)
    if fa is None or fb is None:
        return fa is None and fb is None, None
    d = abs(fa - fb)
    return d <= ABS_TOL + REL_TOL * max(abs(fa), abs(fb)), d


def _as_float(v):
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def compare(ours: dict, accepted: dict, *, fields=None) -> list[dict]:
    """The discrepancy register: a list of entries {session, security_id, field, kind, ours, accepted, difference}.
    kind is "missing_in_ours", "missing_in_accepted", "identity", "state" or "number". Fields absent from the
    accepted file (None after the column map) are not compared and are listed by `uncompared`."""
    fields = tuple(fields or (IDENTITY + STATES + NUMBERS))
    reg = []
    for key in sorted(set(ours) | set(accepted)):
        a, b = ours.get(key), accepted.get(key)
        if a is None or b is None:
            reg.append({"session": key[0], "security_id": key[1], "field": None,
                        "kind": "missing_in_ours" if a is None else "missing_in_accepted",
                        "ours": None if a is None else a.get("category"),
                        "accepted": None if b is None else b.get("category"), "difference": None})
            continue
        for f in fields:
            if b.get(f) is None:
                continue
            if f in NUMBERS:
                same, d = _same_number(a.get(f), b.get(f))
                kind = "number"
            else:
                same, d = (a.get(f) or "") == (b.get(f) or ""), None
                kind = "identity" if f in IDENTITY else "state"
            if not same:
                reg.append({"session": key[0], "security_id": key[1], "field": f, "kind": kind,
                            "ours": a.get(f), "accepted": b.get(f), "difference": d})
    return reg


def uncompared(accepted: dict) -> list[str]:
    """Fields the accepted file does not carry: they were not checked, which the report must say."""
    first = next(iter(accepted.values()), {})
    return [f for f in IDENTITY + STATES + NUMBERS if first.get(f) is None]


def explain(register: list[dict], explanations: list[dict]) -> list[dict]:
    """Mark entries explained. Each explanation matches on any of session, security_id, field, kind (all given keys
    must match) and carries a `reason`. An explanation is evidence written by a person, kept with the register."""
    out = []
    for e in register:
        why = next((x["reason"] for x in explanations
                    if all(e.get(k) == v for k, v in x.items() if k != "reason")), None)
        out.append({**e, "explained": why})
    return out


def report(ours: dict, accepted: dict, register: list[dict], target: dict | None = None) -> dict:
    """Summary of a reconciliation: totals beside the cell register, counts by field and kind, and the verdict."""
    by = {}
    for e in register:
        k = f"{e['kind']}:{e['field']}" if e["field"] else e["kind"]
        by[k] = by.get(k, 0) + 1
    open_ = [e for e in register if not e.get("explained")]
    found = _totals(ours)
    return {"cells_ours": len(ours), "cells_accepted": len(accepted), "discrepancies": len(register),
            "unexplained": len(open_), "by_field": dict(sorted(by.items())),
            "fields_not_compared": uncompared(accepted),
            "category_totals_ours": found, "category_totals_accepted": _totals(accepted),
            "totals_differ_from_target": LN.reconcile(found, target) if target else None,
            "passed": not open_ and len(ours) == len(accepted) and not uncompared(accepted),
            "note": "equal category totals alone are not reconciliation: every cell is compared"}


def write_register(register: list[dict], path: Path) -> str:
    """The register as CSV (one row per discrepancy); returns its sha256."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ("session", "security_id", "field", "kind", "ours", "accepted", "difference", "explained")
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for e in register:
            w.writerow(["" if e.get(c) is None else e.get(c) for c in cols])
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- command line (runs on Arhaan's PC)
def main(argv=None):
    import argparse
    import datetime as dt

    import duckdb

    from . import kernels, pit, replay
    ap = argparse.ArgumentParser(description="Cell-by-cell C05 reconciliation of H20 and H40 (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=dt.date.fromisoformat, required=True, help="the last session of the panel")
    ap.add_argument("--sessions", type=int, default=1500, help="panel length loaded, including warm-up")
    ap.add_argument("--first", type=dt.date.fromisoformat, required=True, help="first session compared")
    ap.add_argument("--accepted", help="CSV of the accepted cells (optional: without it, only our cells are written)")
    ap.add_argument("--columns", help="JSON file mapping our column names to the accepted file's")
    ap.add_argument("--explanations", help="JSON list of explanations for known differences")
    ap.add_argument("--fingerprint", default="unknown", help="the research database's fingerprint, recorded")
    ap.add_argument("--out", default="runtime/rulebook/c05")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    inp = replay.prepare(panel, kernels.assumed_reference(panel), None)
    rows = [t for t, d in enumerate(panel.sessions) if d >= a.first]
    out = Path(a.out)
    manifest = write_cells(cells(inp, rows), out / "cells_ours.csv", source_fingerprint=a.fingerprint)
    result = {"ours": manifest}
    if a.accepted:
        cols = json.loads(Path(a.columns).read_text()) if a.columns else None
        expl = json.loads(Path(a.explanations).read_text()) if a.explanations else []
        ours, acc = read_cells(out / "cells_ours.csv"), read_cells(Path(a.accepted), cols)
        reg = explain(compare(ours, acc), expl)
        result["register_sha256"] = write_register(reg, out / "discrepancies.csv")
        result["report"] = report(ours, acc, reg, LN.C05_PANEL)
    (out / "c05_report.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result.get("report", manifest), indent=2, default=str))


if __name__ == "__main__":
    main()
