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


MISSING_TOKENS = frozenset({"", "na", "nan", "null", "none"})   # written for an unknown value (case ignored)
MALFORMED = object()                                             # a value that is neither a number nor unknown
EXPECTED_CELLS = sum(LN.C05_PANEL.values())                      # 50,380: the thesis C05 panel
CLASSIFICATIONS = ("data_difference", "definition_difference", "rounding", "defect", "other")


def _as_float(v):
    """None for a value written as unknown (MISSING_TOKENS), MALFORMED for anything else that is not a finite
    number (G3.4: a corrupted value is never treated as a missing one)."""
    if v is None or str(v).strip().lower() in MISSING_TOKENS:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return MALFORMED
    return x if math.isfinite(x) else MALFORMED


def _same_number(a, b) -> tuple[bool, float | None]:
    fa, fb = _as_float(a), _as_float(b)
    if fa is MALFORMED or fb is MALFORMED:
        return False, None
    if fa is None or fb is None:
        return fa is None and fb is None, None
    d = abs(fa - fb)
    return d <= ABS_TOL + REL_TOL * max(abs(fa), abs(fb)), d


def compare(ours: dict, accepted: dict, *, fields=None) -> list[dict]:
    """The discrepancy register: a list of entries {session, security_id, field, kind, ours, accepted, difference}.
    kind is "missing_in_ours", "missing_in_accepted", "identity", "state", "number", "malformed" (a numeric field
    on either side that is neither a number nor written as unknown) or "field_missing" (the accepted row has no
    value for a required field at all). Nothing is skipped: every required field of every cell is examined."""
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
            if b.get(f) is None or a.get(f) is None:
                reg.append({"session": key[0], "security_id": key[1], "field": f, "kind": "field_missing",
                            "ours": a.get(f), "accepted": b.get(f), "difference": None})
                continue
            if f in NUMBERS:
                bad = _as_float(a.get(f)) is MALFORMED or _as_float(b.get(f)) is MALFORMED
                same, d = _same_number(a.get(f), b.get(f))
                kind = "malformed" if bad else "number"
            else:
                same, d = a.get(f) == b.get(f), None
                kind = "identity" if f in IDENTITY else "state"
            if not same:
                reg.append({"session": key[0], "security_id": key[1], "field": f, "kind": kind,
                            "ours": a.get(f), "accepted": b.get(f), "difference": d})
    return reg


def uncompared(accepted: dict) -> dict:
    """{field: rows without it} over EVERY accepted row (G3.4): a field some rows lack was not fully checked."""
    out = {}
    for row in accepted.values():
        for f in IDENTITY + STATES + NUMBERS:
            if row.get(f) is None:
                out[f] = out.get(f, 0) + 1
    return out


def explain(register: list[dict], explanations: list[dict]) -> tuple[list[dict], list[dict]]:
    """Attach explanations to entries (G3.3). An explanation names ONE discrepancy exactly (session, security_id,
    field, with field null for a missing cell) and carries a `reason`, a `classification` from CLASSIFICATIONS and
    the `reviewer` who examined it. Broad rules are refused: one returned in the second list, never applied.
    Explanations feed only the investigation verdict; they never make cells equivalent. Returns (register with
    `explained`, `classification` and `reviewer` per entry, refused explanations with their reason)."""
    index, refused = {}, []
    for x in explanations:
        need = [k for k in ("session", "security_id", "field", "reason", "classification", "reviewer") if k not in x]
        if need or not str(x.get("reason") or "").strip() or not str(x.get("reviewer") or "").strip():
            refused.append({**x, "refused": f"must name one discrepancy exactly and give reason, classification "
                                            f"and reviewer (missing: {', '.join(need) or 'a non-empty value'})"})
            continue
        if x["classification"] not in CLASSIFICATIONS:
            refused.append({**x, "refused": f"classification must be one of {', '.join(CLASSIFICATIONS)}"})
            continue
        index[(x["session"], x["security_id"], x["field"])] = x
    keys = {(e["session"], e["security_id"], e["field"]) for e in register}
    refused += [{**x, "refused": "matches no discrepancy in the register"} for k, x in index.items() if k not in keys]
    out = []
    for e in register:
        x = index.get((e["session"], e["security_id"], e["field"]))
        out.append({**e, "explained": None if x is None else x["reason"],
                    "classification": None if x is None else x["classification"],
                    "reviewer": None if x is None else x["reviewer"]})
    return out, refused


def keys_sha256(cells_: dict) -> str:
    """Hash of the sorted (session, security_id) key set: names the exact panel, not only its size (G3.1)."""
    text = "\n".join(f"{s},{i}" for s, i in sorted(cells_))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def exact_equivalence(ours: dict, accepted: dict, register: list[dict], *, pin: dict | None,
                      accepted_sha256: str | None, source_fingerprint: str | None,
                      source_digest_sha256: str | None = None) -> dict:
    """Verdict 1 (G3): exact equivalence. Passes only when every one of these holds:
      * a pinned acceptance record exists (`pin`: the agreed identity of the frozen Phase 5 checkpoint, written by
        the people who froze it, never by this tool) and the accepted file's sha256 equals pin["accepted_sha256"]
        (G3.2);
      * our input fingerprint, computed from the data the engine consumed, equals pin["source_fingerprint"] (G3.2);
      * when pinned, the database-level source digest (`source_digest`) equals pin["source_digest"];
      * both sides hold exactly pin["cells"] cells (default EXPECTED_CELLS, 50,380), the same key set, and, when
        pinned, a key set whose hash equals pin["keys_sha256"] and sessions from pin["first_session"] to
        pin["last_session"] (G3.1);
      * every required field is present in every accepted row and no value is malformed (G3.4);
      * the register is empty: explanations do not count here (G3.3).
    Returns {"passed", "failures": [...]}; every failure is listed, not only the first."""
    fail = []
    pin = pin or {}
    if not pin:
        fail.append("no pinned acceptance record: the accepted panel's identity is not established")
    if pin.get("accepted_sha256") is None or accepted_sha256 != pin.get("accepted_sha256"):
        fail.append(f"accepted file sha256 {accepted_sha256} does not equal the pinned {pin.get('accepted_sha256')}")
    if pin.get("source_fingerprint") is None or source_fingerprint != pin.get("source_fingerprint"):
        fail.append(f"input fingerprint {source_fingerprint} does not equal the pinned {pin.get('source_fingerprint')}")
    if pin.get("source_digest") and source_digest_sha256 != pin["source_digest"]:
        fail.append(f"database source digest {source_digest_sha256} does not equal the pinned {pin['source_digest']}")
    want = int(pin.get("cells", EXPECTED_CELLS))
    if len(accepted) != want or len(ours) != want:
        fail.append(f"cells: ours {len(ours)}, accepted {len(accepted)}, expected {want}")
    if set(ours) != set(accepted):
        fail.append(f"key sets differ: {len(set(accepted) - set(ours))} accepted cells missing in ours, "
                    f"{len(set(ours) - set(accepted))} extra")
    if pin.get("keys_sha256") and keys_sha256(accepted) != pin["keys_sha256"]:
        fail.append("the accepted key set's hash does not equal the pinned keys_sha256")
    days = sorted({k[0] for k in accepted})
    for side, name in ((0, "first_session"), (-1, "last_session")):
        if pin.get(name) and (not days or days[side] != pin[name]):
            fail.append(f"{name}: {days[side] if days else None}, pinned {pin[name]}")
    gaps = uncompared(accepted)
    if gaps:
        fail.append(f"required fields absent from accepted rows: {gaps}")
    bad = sum(1 for e in register if e["kind"] == "malformed")
    if bad:
        fail.append(f"{bad} malformed numeric values")
    if register:
        fail.append(f"{len(register)} discrepancies (explained or not, a discrepancy is not equivalence)")
    return {"passed": not fail, "failures": fail}


def investigation(register: list[dict], refused: list[dict]) -> dict:
    """Verdict 2 (G3.3): every discrepancy has been examined, classified and documented by a named reviewer.
    It never implies exact equivalence."""
    open_ = [e for e in register if not e.get("explained")]
    by_class = {}
    for e in register:
        if e.get("classification"):
            by_class[e["classification"]] = by_class.get(e["classification"], 0) + 1
    return {"complete": not open_ and not refused, "entries": len(register), "unexplained": len(open_),
            "by_classification": dict(sorted(by_class.items())), "explanations_refused": len(refused),
            "defects": by_class.get("defect", 0),
            "note": "a completed investigation documents the differences; it is not equivalence"}


def report(ours: dict, accepted: dict, register: list[dict], target: dict | None = None, *, pin: dict | None = None,
           accepted_sha256: str | None = None, source_fingerprint: str | None = None, refused=(),
           source_digest_sha256: str | None = None) -> dict:
    """Summary of a reconciliation: the two separate verdicts, counts by field and kind, totals beside them."""
    by = {}
    for e in register:
        k = f"{e['kind']}:{e['field']}" if e["field"] else e["kind"]
        by[k] = by.get(k, 0) + 1
    found = _totals(ours)
    exact = exact_equivalence(ours, accepted, register, pin=pin, accepted_sha256=accepted_sha256,
                              source_fingerprint=source_fingerprint, source_digest_sha256=source_digest_sha256)
    return {"cells_ours": len(ours), "cells_accepted": len(accepted), "cells_expected": int((pin or {}).get(
                "cells", EXPECTED_CELLS)), "discrepancies": len(register), "by_field": dict(sorted(by.items())),
            "fields_not_compared": uncompared(accepted),
            "category_totals_ours": found, "category_totals_accepted": _totals(accepted),
            "totals_differ_from_target": LN.reconcile(found, target) if target else None,
            "exact_equivalence": exact, "investigation": investigation(register, list(refused)),
            "passed": exact["passed"],
            "note": "passed means exact equivalence only; equal totals or explained differences never pass"}


def input_fingerprint(panel, ref) -> str:
    """sha256 of the inputs the engine consumed: sessions, ids, every raw published field, returns and their
    reasons, corporate-action factors (and the register applied to them, if any), series, symbols, index closes,
    and who was tracked with which classification on each row (G3.2). Two runs on the same inputs give the same fingerprint; any changed input changes it."""
    h = hashlib.sha256()

    def put(name, a):
        a = np.asarray(a)
        h.update(f"|{name}|{a.shape}|".encode())
        if a.dtype.kind in "fiub":
            h.update(np.ascontiguousarray(a, dtype=np.float64 if a.dtype.kind == "f" else a.dtype).tobytes())
        else:
            h.update("\x1f".join("" if v is None else str(v) for v in a.ravel()).encode("utf-8"))
    put("sessions", [d.isoformat() for d in panel.sessions])
    put("ids", [str(i) for i in panel.ids])
    for k in sorted(panel.raw):
        put(f"raw.{k}", panel.raw[k])
    for name in ("ret", "ret_reason", "factor", "series", "symbol"):
        put(name, getattr(panel, name))
    for k in sorted(panel.index_close):
        put(f"index.{k}", panel.index_close[k])
    if getattr(panel, "register", None) is not None:          # only when a register was applied (old prints hold)
        put("register", [panel.register])
    put("tracked", ref.tracked)
    put("provenance", ref.provenance)
    seen = {}
    for m in ref.classification:              # usually one mapping repeated: hash each distinct one once, in order
        if id(m) not in seen:
            seen[id(m)] = len(seen)
            put(f"classification.{seen[id(m)]}", sorted(f"{k}={v!r}" for k, v in dict(m).items()))
    put("classification.rows", [seen[id(m)] for m in ref.classification])
    return h.hexdigest()


# Database-level source identity (proposed procedure, docs/c05_fingerprint_procedure.md). Unlike
# input_fingerprint, which hashes this engine's in-memory panel, this digest can be recomputed by any independent
# implementation from the DuckDB file alone, so both sides can agree they started from the same rows.
SOURCES = (
    ("clean.stock_eod_1d", "trade_date"),
    ("clean.index_eod_1d", "trade_date"),
    ("ref.trading_day", "trade_date"),
    ("ref.corporate_action", None),
    ("ref.symbol_change", None),
    ("intel.symbol_history", None),
)


def canonical_value(v) -> str:
    """One value in the agreed text form: NULL -> \\N; float -> float.hex() (exact, platform independent; NaN and
    infinities are written nan / inf / -inf); date and timestamp -> ISO 8601; bool -> true / false; else str()."""
    import datetime as _dt
    import math as _m
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return ("nan" if _m.isnan(v) else ("inf" if v > 0 else "-inf")) if not _m.isfinite(v) else v.hex()
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.isoformat()
    return str(v)


def table_digest(con, table: str, date_col: str | None, first, last) -> dict:
    """sha256 of a table's rows in the agreed form: columns in name order, rows sorted by every column's canonical
    text, fields joined by U+001F and rows by newline. With `date_col`, only rows with first <= date <= last."""
    schema, name = table.split(".")
    cols = sorted(r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = ? AND table_name = ?",
        [schema, name]).fetchall())
    if not cols:
        return {"table": table, "present": False}
    sql = "SELECT " + ", ".join(f'"{c}"' for c in cols) + f" FROM {table}"
    args = []
    if date_col:
        sql += f' WHERE "{date_col}" BETWEEN ? AND ?'
        args = [first, last]
    lines = sorted("\x1f".join(canonical_value(v) for v in row) for row in con.execute(sql, args).fetchall())
    h = hashlib.sha256()
    h.update(("\x1f".join(cols) + "\n").encode("utf-8"))
    for ln in lines:
        h.update((ln + "\n").encode("utf-8"))
    return {"table": table, "present": True, "columns": cols, "rows": len(lines),
            "window": [str(first), str(last)] if date_col else None, "sha256": h.hexdigest()}


def source_digest(con, first, last) -> dict:
    """Per-table digests of SOURCES and one combined sha256 over their canonical JSON."""
    tables = [table_digest(con, t, d, first, last) for t, d in SOURCES]
    combined = hashlib.sha256(json.dumps(tables, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"procedure": "c05-source-digest-v1", "tables": tables, "sha256": combined}


def write_register(register: list[dict], path: Path) -> str:
    """The register as CSV (one row per discrepancy); returns its sha256."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ("session", "security_id", "field", "kind", "ours", "accepted", "difference", "explained",
            "classification", "reviewer")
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
    ap.add_argument("--pin", help="JSON: the pinned identity of the accepted panel (accepted_sha256, "
                                  "source_fingerprint, cells, keys_sha256, first_session, last_session); "
                                  "without it exact equivalence cannot pass")
    ap.add_argument("--out", default="runtime/rulebook/c05")
    a = ap.parse_args(argv)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    ref = kernels.assumed_reference(panel)
    inp = replay.prepare(panel, ref, None)
    rows = [t for t, d in enumerate(panel.sessions) if d >= a.first]
    out = Path(a.out)
    fingerprint = input_fingerprint(panel, ref)
    digest = source_digest(con, panel.sessions[0], panel.sessions[-1])
    out.mkdir(parents=True, exist_ok=True)
    (out / "source_digest.json").write_text(json.dumps(digest, indent=2, default=str), encoding="utf-8")
    manifest = write_cells(cells(inp, rows), out / "cells_ours.csv", source_fingerprint=fingerprint)
    result = {"ours": manifest, "source_digest": digest["sha256"], "input_fingerprint": fingerprint}
    if a.accepted:
        cols = json.loads(Path(a.columns).read_text()) if a.columns else None
        expl = json.loads(Path(a.explanations).read_text()) if a.explanations else []
        pin = json.loads(Path(a.pin).read_text()) if a.pin else None
        ours, acc = read_cells(out / "cells_ours.csv"), read_cells(Path(a.accepted), cols)
        reg, refused = explain(compare(ours, acc), expl)
        result["register_sha256"] = write_register(reg, out / "discrepancies.csv")
        result["explanations_refused"] = refused
        result["report"] = report(ours, acc, reg, LN.C05_PANEL, pin=pin, accepted_sha256=file_sha256(a.accepted),
                                  source_fingerprint=fingerprint, refused=refused,
                                  source_digest_sha256=digest["sha256"])
    (out / "c05_report.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result.get("report", manifest), indent=2, default=str))


if __name__ == "__main__":
    main()
