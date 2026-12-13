"""Standalone G3 / C05 reproduction from explicit dated inputs (research only; nothing here is read by `live/`).

`reconcile.main` loads its panel from the research database (`pit.load`: every security in the window, the
database's own calendar and identity map). This command instead takes every input as a named file, so an
independent reviewer can authenticate exactly what was consumed:

  --profile         predecessor/1 (the calendar declares one predecessor session and the source has a row on it) or
                    cold-start/1 (no predecessor, no prior-day file; the original C05 window starts cold)
  --calendar        session,kind: the `predecessor` (predecessor/1 only), the analysis sessions, and any `muhurat`
                    sessions between them
  --identities      the ordered security axis (identity.csv: column, security_id, optional accepted_symbol)
  --source          raw dated daily rows: session, security_id, symbol, close, prev_close; optionally open, high,
                    low, volume together (other columns ignored)
  --actions         the audited corporate-action register (archived action_evidence.json or the register format)
  --membership      session, security_id, eligible (true/false) for every cell: retrospective, not point in time
  --classification  session, security_id, sector_id, sector, industry_id, industry, provenance for every cell
  --labels          session, security_id, symbol (optional source): sparse display-only crosswalk, never used in a
                    calculation
  --accepted        the accepted cells (accepted_c05.csv) and --columns its column map, read only after our cells
                    are written
  --pin             the independently pinned identity of the accepted panel

Return arithmetic: the original Phase 3B path through the shared code, nothing re-implemented. Exchange returns are
return_continuity.reconcile on the raw close against the published previous close (the original denominator); an
audited share-count event makes it close / (previous actual close x factor) - 1, so an unrebased reset is applied
once (TECHM 30 Nov 2026: +4.8018%, the overnight gap stays unknown) and a source that already rebased is not applied
twice; a complex event (VEDL) and an unmatched extreme stay unknown; the gate is load_research's action-aware one
(price anchor, the 25% extreme limit unless verified). validated_returns.prepare then folds them onto the analysis
sessions with returns.fold_intervals, expm1 of the summed log1p, for every interval including a single session, so a
Muhurat session joins the next interval and the first analysis row is warm-up. No epsilon, no rounding and no
special case for any security: ITC's 25 Sep 2026 sign is whatever this arithmetic gives.

Every key, every field and every state is compared, unavailable values included (reconcile.compare). The receipt
records the sha256 of every input file, a digest of the rows actually consumed from each, a candidate source
fingerprint (procedure SOURCE_PROCEDURE), and the code modules loaded. It is a candidate: it never marks itself
accepted. exact_equivalence.passed needs an independent pin naming this procedure and fingerprint; the command
exits 0 only then, 1 when the comparison ran but did not pass, 2 when required evidence is missing or invalid.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np

from . import calendar as cal_mod, pit, reconcile as rc

VERSION = "MarketPulse.C05.standalone/1"
SOURCE_PROCEDURE = "c05-standalone-source/2"      # /2 binds the start profile; /1 (9edd4d7) did not
PROFILE_PREDECESSOR = "predecessor/1"   # the calendar declares one predecessor session; the source has a row on it
PROFILE_COLD_START = "cold-start/1"     # no predecessor and no prior-day file: the first analysis session starts cold
PROFILES = (PROFILE_PREDECESSOR, PROFILE_COLD_START)
RECEIPT_KIND = "MarketPulse.C05.standalone-receipt/1"
PROPOSAL_KIND = "MarketPulse.C05.retrospective-checkpoint-proposal/1"


@dataclass(frozen=True)
class Scope:
    first: str
    last: str
    sessions: int
    identities: int


SCOPE_C05_V2 = Scope("2026-01-01", "2026-12-07", 229, 220)     # the original Phase 5 panel: 50,380 cells
OUTPUTS = ("cells_ours.csv", "cells_ours.csv.manifest.json", "discrepancies.csv", "c05_standalone_receipt.json",
           "retrospective_checkpoint_proposal.json")
ARITHMETIC = ("return_continuity.reconcile on raw close and published prev_close (audited share-count factor: "
              "close / (previous close x factor) - 1), the load_research action-aware gate, then "
              "validated_returns.prepare / returns.fold_intervals: expm1(sum log1p) for every interval, singletons "
              "included; first analysis row warm-up; no epsilon, no rounding, no special case")
OUTPUT_COLUMNS = frozenset(rc.STATES + rc.NUMBERS) - {"eligible"}   # an input carrying these is an output


class Refused(ValueError):
    """Required evidence is missing or invalid: nothing is computed."""


# ---------------------------------------------------------------- reading inputs
def _read_bytes(path) -> bytes:
    p = Path(path)
    if not p.is_file():
        raise Refused(f"required input not found: {p}")
    return p.read_bytes()


def _rows(path, need, name):
    data = _read_bytes(path)
    text = (gzip.decompress(data) if str(path).endswith(".gz") else data).decode("utf-8-sig")
    rd = csv.DictReader(io.StringIO(text))
    head = rd.fieldnames or []
    missing = [c for c in need if c not in head]
    if missing:
        raise Refused(f"{name}: missing columns {missing}")
    leaked = sorted(OUTPUT_COLUMNS & set(head))
    if leaked:
        raise Refused(f"{name}: carries C05 output columns {leaked}; reference outputs are never an input")
    return list(rd), {"file": Path(path).name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def _day(v, name):
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError:
        raise Refused(f"{name}: not a date: {v!r}") from None


def _price(v, name):
    s = "" if v is None else str(v).strip()
    if s == "":
        return math.nan
    try:
        x = float(s)
    except ValueError:
        raise Refused(f"{name}: not a number: {v!r}") from None
    if not math.isfinite(x):
        raise Refused(f"{name}: not a finite number: {v!r}")
    return x


def _digest(lines) -> str:
    h = hashlib.sha256()
    for ln in lines:
        h.update((ln + "\n").encode("utf-8"))
    return h.hexdigest()


def _line(*values) -> str:
    return "\x1f".join(rc.canonical_value(v) for v in values)


def load_calendar(path, scope: Scope, profile: str = PROFILE_PREDECESSOR):
    """predecessor/1: exactly one predecessor before the first analysis session. cold-start/1: no predecessor at all;
    the first declared session is the first analysis session. Either way the analysis sessions must equal the scope."""
    if profile not in PROFILES:
        raise Refused(f"unknown start profile {profile!r}; one of {list(PROFILES)}")
    rows, rec = _rows(path, ("session", "kind"), "calendar")
    seen, out = set(), []
    for r in rows:
        d, kind = _day(r["session"], "calendar"), str(r["kind"]).strip().lower()
        if kind not in ("predecessor", "analysis", "muhurat"):
            raise Refused(f"calendar: unknown kind {kind!r} on {d}")
        if d in seen:
            raise Refused(f"calendar: {d} appears twice")
        seen.add(d)
        out.append((d, kind))
    out.sort()
    analysis = [d for d, k in out if k == "analysis"]
    pred = [d for d, k in out if k == "predecessor"]
    fail = []
    if profile == PROFILE_PREDECESSOR and len(pred) != 1:
        fail.append(f"profile {profile}: exactly one declared predecessor needed, found {len(pred)}")
    if profile == PROFILE_COLD_START and pred:
        fail.append(f"profile {profile}: a predecessor is declared ({pred[0]}); a cold start has none")
    if profile == PROFILE_COLD_START and out and analysis and out[0][0] != analysis[0]:
        fail.append(f"profile {profile}: a session is declared before the first analysis session")
    if len(analysis) != scope.sessions:
        fail.append(f"{len(analysis)} analysis sessions, the scope has {scope.sessions}")
    if analysis and (analysis[0].isoformat() != scope.first or analysis[-1].isoformat() != scope.last):
        fail.append(f"analysis sessions {analysis[0]}..{analysis[-1]}, the scope is {scope.first}..{scope.last}")
    if pred and analysis and not pred[0] < analysis[0]:
        fail.append("the predecessor is not before the first analysis session")
    if pred and out and out[0][0] != pred[0]:
        fail.append("a session is declared before the predecessor")
    if out and out[-1][1] != "analysis":
        fail.append("a session is declared after the last analysis session")
    if fail:
        raise Refused("calendar: " + "; ".join(fail))
    sessions = [cal_mod.Session(d, "muhurat" if k == "muhurat" else "regular", k != "muhurat") for d, k in out]
    rec["consumed"] = {"rows": len(out), "sha256": _digest(_line(d, k) for d, k in out)}
    return cal_mod.Calendar.from_sessions(sessions), tuple(analysis), (pred[0] if pred else None), rec


def load_identities(path, scope: Scope):
    rows, rec = _rows(path, ("column", "security_id"), "identities")
    try:
        ordered = sorted(rows, key=lambda r: int(r["column"]))
    except ValueError:
        raise Refused("identities: column is not an integer") from None
    if [int(r["column"]) for r in ordered] != list(range(len(ordered))):
        raise Refused("identities: columns are not 0..N-1")
    ids = tuple(str(r["security_id"]).strip() for r in ordered)
    if len(set(ids)) != len(ids) or any(not i for i in ids):
        raise Refused("identities: duplicate or empty security id")
    if len(ids) != scope.identities:
        raise Refused(f"identities: {len(ids)} securities, the scope has {scope.identities}")
    names = [str(r.get("accepted_symbol") or "").strip() for r in ordered]
    rec["consumed"] = {"rows": len(ids), "sha256": _digest(_line(j, i, n) for j, (i, n) in enumerate(zip(ids, names)))}
    return ids, names, rec


def _grid(path, name, cols, days, ids):
    """Every (session, security_id) of the window exactly once; returns {key: row}."""
    rows, rec = _rows(path, ("session", "security_id") + cols, name)
    want_days, want_ids = set(days), set(ids)
    out = {}
    for r in rows:
        k = (_day(r["session"], name), str(r["security_id"]).strip())
        if k[0] not in want_days or k[1] not in want_ids:
            raise Refused(f"{name}: {k[0]} {k[1]} is outside the declared window or identities")
        if k in out:
            raise Refused(f"{name}: {k[0]} {k[1]} appears twice")
        out[k] = r
    if len(out) != len(days) * len(ids):
        raise Refused(f"{name}: {len(out)} cells, the window has {len(days) * len(ids)}; every cell is required")
    return out, rec


def load_membership(path, days, ids):
    g, rec = _grid(path, "membership", ("eligible",), days, ids)
    T, N = len(days), len(ids)
    eligible = np.zeros((T, N), bool)
    lines = []
    for t, d in enumerate(days):
        for j, i in enumerate(ids):
            v = str(g[(d, i)]["eligible"]).strip().lower()
            if v not in ("true", "false"):
                raise Refused(f"membership: eligible must be true or false, got {v!r} at {d} {i}")
            eligible[t, j] = v == "true"
            lines.append(_line(d, i, v))
    rec["consumed"] = {"rows": len(lines), "sha256": _digest(lines), "vintage": "retrospective"}
    return eligible, rec


def load_classification(path, days, ids):
    cols = ("sector_id", "sector", "industry_id", "industry", "provenance")
    g, rec = _grid(path, "classification", cols, days, ids)
    T, N = len(days), len(ids)
    sec_id = np.full((T, N), "", object)
    ind_id = np.full((T, N), "", object)
    sec_name = np.full((T, N), "", object)
    ind_name = np.full((T, N), "", object)
    prov, lines = [], []
    for t, d in enumerate(days):
        p = {str(g[(d, i)]["provenance"]).strip() for i in ids}
        if len(p) != 1:
            raise Refused(f"classification: provenance differs within {d}: {sorted(p)}")
        prov.append(p.pop())
        for j, i in enumerate(ids):
            r = g[(d, i)]
            sec_id[t, j], sec_name[t, j] = str(r["sector_id"]).strip(), str(r["sector"]).strip()
            ind_id[t, j], ind_name[t, j] = str(r["industry_id"]).strip(), str(r["industry"]).strip()
            lines.append(_line(d, i, sec_id[t, j], sec_name[t, j], ind_id[t, j], ind_name[t, j], prov[t]))
    rec["consumed"] = {"rows": len(lines), "sha256": _digest(lines), "vintage": "retrospective"}
    return {"sector_id": sec_id, "industry_id": ind_id, "sector": sec_name, "industry": ind_name,
            "provenance": np.array(prov)}, rec


def load_labels(path, days, ids, default=None):
    """Display-only crosswalk: session, security_id, symbol (source optional). Sparse: a row sets the label from its
    session on, until the next row for that security; before a security's first row the identity file's
    accepted_symbol is used. A full grid is the special case of one row per cell. Never used in any calculation."""
    rows, rec = _rows(path, ("session", "security_id", "symbol"), "labels")
    want, last = set(ids), days[-1]
    per, ignored, lines = {i: [] for i in ids}, 0, []
    seen = set()
    for r in rows:
        d, i = _day(r["session"], "labels"), str(r["security_id"]).strip()
        if i not in want or d > last:
            ignored += 1
            continue
        if (d, i) in seen:
            raise Refused(f"labels: {d} {i} appears twice")
        seen.add((d, i))
        sym, src = str(r["symbol"]).strip(), str(r.get("source") or "").strip()
        per[i].append((d, sym))
        lines.append(_line(d, i, sym, src))
    lines.sort()
    T, N = len(days), len(ids)
    sym = np.full((T, N), "", object)
    fallback = 0
    for j, i in enumerate(ids):
        marks, k, cur = sorted(per[i]), 0, None
        for t, d in enumerate(days):
            while k < len(marks) and marks[k][0] <= d:
                cur, k = marks[k][1], k + 1
            if cur is None:
                fallback += 1
            sym[t, j] = cur if cur is not None else (default[j] if default else "")
    rec["consumed"] = {"rows": len(lines), "sha256": _digest(lines), "ignored_rows": ignored,
                       "cells_from_identity_accepted_symbol": fallback, "use": "display only"}
    return sym, rec


OHLCV = ("open", "high", "low", "volume")


def load_source(path, calendar, days, predecessor, ids):
    """Raw rows on the exchange axis (first analysis session to the last, Muhurat included) as matrices.
    Required: session, security_id, symbol, close, prev_close. Optional, all four or none: open, high, low, volume
    (the original OHLC anchor check). Rows outside the declared sessions or identities are counted, unused."""
    rows, rec = _rows(path, ("session", "security_id", "symbol", "close", "prev_close"), "source")
    head = set(rows[0]) if rows else set()
    has = [c for c in OHLCV if c in head]
    if has and len(has) != len(OHLCV):
        raise Refused(f"source: open, high, low and volume go together; found only {has}")
    exchange = tuple(s.day for s in calendar.sessions if days[0] <= s.day <= days[-1])
    row, col = {d: t for t, d in enumerate(exchange)}, {i: j for j, i in enumerate(ids)}
    shape = (len(exchange), len(ids))
    data = {f: np.full(shape, np.nan) for f in ("close", "prev_close") + OHLCV}
    symbol = np.full(shape, None, object)
    seen, ignored, lines, pred_lines = set(), 0, [], []
    pred_seen = set()
    for r in rows:
        d, i = _day(r["session"], "source"), str(r["security_id"]).strip()
        if predecessor is not None and i in col and d == predecessor:
            # the declared predecessor is required evidence: hashed into the consumed rows, checked for duplicates;
            # the original window's first analysis row stays unknown, so no return is computed from it
            if i in pred_seen:
                raise Refused(f"source: {i} has two rows on {d}")
            pred_seen.add(i)
            pv = [_price(r[f], f"source {f}") for f in ("close", "prev_close") + (OHLCV if has else ())]
            pred_lines.append(_line(d, i, str(r["symbol"]).strip(), *pv))
            continue
        if d not in row or i not in col:
            ignored += 1
            continue
        if (d, i) in seen:
            raise Refused(f"source: {i} has two rows on {d}")
        seen.add((d, i))
        t, j = row[d], col[i]
        vals = [_price(r[f], f"source {f}") for f in ("close", "prev_close") + (OHLCV if has else ())]
        for f, v in zip(("close", "prev_close") + (OHLCV if has else ()), vals):
            data[f][t, j] = v
        symbol[t, j] = str(r["symbol"]).strip()
        lines.append(_line(d, i, symbol[t, j], *vals))
    if predecessor is not None and not pred_lines:
        raise Refused(f"source: no row on the declared predecessor {predecessor}")
    lines = sorted(lines + pred_lines)
    rec["consumed"] = {"rows": len(lines), "sha256": _digest(lines), "ignored_rows": ignored,
                       "predecessor_rows": len(pred_lines),
                       "columns": ["session", "security_id", "symbol", "close", "prev_close"] + (list(OHLCV) if has else []),
                       "anchor": "open/high/low/close/volume (original)" if has else
                                 "close only: open, high, low and volume were not supplied"}
    return {"exchange": exchange, "data": data, "symbol": symbol, "ohlcv": bool(has)}, rec


# ---------------------------------------------------------------- the panel and its returns
def project_actions(actions, exchange, symbol, close, previous):
    """corporate_actions.Registry.project, matching each event on the raw source's own dated symbol (a security can
    change symbol), never on a display label and never on a nearby day."""
    row = {d: t for t, d in enumerate(exchange)}
    shape = close.shape
    factor, verified = np.full(shape, np.nan), np.zeros(shape, bool)
    blocked = np.full(shape, "", dtype="U40")
    counts = {"share_count": 0, "complex": 0, "verified_extreme": 0, "extreme_evidence_mismatch": 0,
              "event_not_in_panel": 0}
    for e in actions.events:
        if not exchange[0] <= e.ex_date <= exchange[-1]:
            continue
        if e.ex_date not in row:
            raise Refused(f"actions: event on a day that is not an exchange session: {e.symbol} {e.ex_date}")
        t = row[e.ex_date]
        cols = [j for j in range(shape[1]) if symbol[t, j] == e.symbol]
        if not cols:
            counts["event_not_in_panel"] += 1
            continue
        for j in cols:
            if e.kind == "share_count":
                factor[t, j] = e.factor
                counts["share_count"] += 1
            elif e.kind == "complex":
                blocked[t, j] = "unresolved_corporate_action"
                counts["complex"] += 1
            elif t and np.isclose(close[t - 1, j], e.prior_close, rtol=0, atol=1e-8) and np.isclose(
                    previous[t, j], e.prior_close, rtol=0, atol=1e-8) and np.isclose(close[t, j], e.close, rtol=0,
                                                                                      atol=1e-8):
                verified[t, j] = True
                counts["verified_extreme"] += 1
            else:
                blocked[t, j] = "extreme_evidence_mismatch"
                counts["extreme_evidence_mismatch"] += 1
    return factor, verified, blocked, counts


def build_panel(calendar, days, predecessor, ids, src, actions):
    """The original Phase 3B arithmetic through the shared code, then a pit.Panel over the analysis sessions.

    Exchange returns are return_continuity.reconcile on the raw close and the published previous close (an audited
    share-count factor makes it close / (previous actual close x factor) - 1), gated exactly as
    validated_returns.load_research's action-aware branch, and folded onto the analysis sessions by
    validated_returns.prepare -> returns.fold_intervals: expm1 of the summed log1p, for every interval, a single
    session included. No epsilon, no rounding, no special case for any security."""
    from ..intelligence import quality, return_continuity as C, validated_returns as VR
    ex, d = src["exchange"], src["data"]
    c, p = d["close"], d["prev_close"]
    factor, verified, blocked, counts = project_actions(actions, ex, src["symbol"], c, p)
    candidate = C.reconcile(c, p, confirmed_factor=factor, allow_unadjusted_reference=True).accepted
    if src["ohlcv"]:
        anchor = quality.price_anchor_mask(d["open"], d["high"], d["low"], c, d["volume"])
    else:
        anchor = np.isfinite(c) & (c > 0)
    anchor &= blocked != "extreme_evidence_mismatch"
    with np.errstate(invalid="ignore"):
        q = anchor & np.isfinite(candidate) & ((np.abs(candidate) <= quality.EXTREME_RETURN) | verified)
    vr = VR.prepare(ex, days, ids, c, p, quality_ok=q, anchor_ok=anchor, confirmed_factor=factor,
                    source_context="c05-standalone: explicit dated files, retrospective", action_aware=True,
                    blocked_reason=blocked, verified_extreme=verified)
    ret = np.array(vr.analytical, dtype=float)
    reason = np.array(vr.analytical_reason, dtype=object)
    reason[0] = ("cold start: no prior session, the first interval is unavailable" if predecessor is None else
                 "warm-up: the interval starts before the window (declared predecessor %s)" % predecessor)
    reason[np.isfinite(ret)] = None
    end = np.asarray(vr.endpoints)
    T, N = len(days), len(ids)
    raw = {f: np.full((T, N), np.nan) for f in pit.FIELDS}
    for f in ("close", "prev_close") + (OHLCV if src["ohlcv"] else ()):
        if f in raw:
            raw[f] = d[f][end].copy()
    fac = np.where(np.isnan(factor), 1.0, factor)[end]
    events = tuple((ids[j], days[t], float(fac[t, j])) for t, j in zip(*np.nonzero(fac != 1.0)))
    panel = pit.Panel(days[-1], tuple(days), tuple(ids), raw, np.full((T, N), None, object), src["symbol"][end],
                      ret, reason, fac, events, {}, {}, True,
                      ("cold start: no predecessor" if predecessor is None else f"declared predecessor {predecessor}",),
                      register=actions.fingerprint)
    exch_reason = np.asarray(vr.exchange_reason)
    applied = {**counts,
               "share_count_accepted": int(np.sum(~np.isnan(factor) & np.char.startswith(
                   exch_reason.astype(str), "confirmed_adjustment"))),
               "validated_returns_fingerprint": vr.fingerprint, "model_version": vr.model_version,
               "exchange_sessions": len(ex)}
    return panel, applied


# ---------------------------------------------------------------- kernels and classifiers
def _groups(level, ids_matrix, sessions):
    from ..intelligence.temporal_groups import TemporalGroups
    gid = tuple(sorted({v for v in ids_matrix.ravel() if v}))
    mask = np.stack([ids_matrix == g for g in gid], axis=1) if gid else np.zeros(
        (ids_matrix.shape[0], 0, ids_matrix.shape[1]), bool)
    return TemporalGroups(level, gid, gid, mask, tuple({} for _ in sessions))


def compute_cells(panel, eligible, cls, labels):
    from types import SimpleNamespace as NS

    from . import kernels as K
    from .live import lanes, leadership, resilience
    r = K.accepted_returns(panel)
    rel = K.stock_leadership.compute(r, eligible, _groups("industry", cls["industry_id"], panel.sessions),
                                     _groups("sector", cls["sector_id"], panel.sessions),
                                     provenance=cls["provenance"])
    ranking = K.stock_ranking.compute(rel)
    cond = K.conditional_return.compute(r, rel)
    res = K.conditional_resilience.daily(cond["residual"], rel["market"].benchmark, rel["peer"].benchmark,
                                         cond["expected"], rel["peer"].identity, eligible)
    run = NS(eligible=eligible, relative=rel, ranking=ranking, conditional=cond, resilience=res)
    L, R = leadership.measure(run), resilience.measure(run)
    view = NS(ids=list(panel.ids), sessions=list(panel.sessions), T=panel.T, N=panel.N, symbol=labels)
    inp = NS(panel=view, run=run, lead=L, res=R, lanes=lanes.classify(L, R), sector=cls["sector"],
             industry=cls["industry"])
    return rc.cells(inp)


# ---------------------------------------------------------------- receipts
def source_fingerprint(scope: Scope, inputs: dict, profile: str = PROFILE_PREDECESSOR) -> str:
    """Candidate fingerprint (SOURCE_PROCEDURE): sha256 over the scope and, per input in a fixed order, the file's
    sha256 and the digest of the rows consumed from it. Not the original G3 fingerprint, which nobody has pinned."""
    parts = {"procedure": SOURCE_PROCEDURE, "profile": profile, "scope": scope.__dict__,
             "inputs": {k: {"sha256": v["sha256"], "consumed": v.get("consumed", {}).get("sha256"),
                            "register": v.get("register")}
                        for k, v in sorted(inputs.items())}}
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def code_manifest() -> dict:
    """sha256 and git blob sha1 of every market_pulse module loaded, plus the checkout's commit if there is one."""
    import platform
    import subprocess
    root = Path(__file__).resolve().parents[2]
    mods = {}
    for name, m in sorted(sys.modules.items()):
        f = getattr(m, "__file__", None)
        if not name.startswith("market_pulse") or not f or not f.endswith(".py"):
            continue
        b = Path(f).read_bytes()
        mods[str(Path(f).resolve().relative_to(root)).replace("\\", "/")] = {
            "sha256": hashlib.sha256(b).hexdigest(),
            "git_blob": hashlib.sha1(b"blob " + str(len(b)).encode() + b"\0" + b).hexdigest()}
    commit = dirty = None
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                                timeout=10).stdout.strip() or None
        if commit:
            dirty = bool(subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "."],
                                        capture_output=True, text=True, timeout=20).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    from .live import order_sheet
    return {"commit": commit, "uncommitted_changes": dirty, "engine_version": order_sheet.engine_version(),
            "python": platform.python_version(), "numpy": np.__version__, "modules": mods}


def pin_failures(pin, *, fingerprint, digests) -> list[str]:
    """What stops a pin from being an independent anchor for this command, beyond reconcile.exact_equivalence."""
    if not pin:
        return ["no independent pin: exact equivalence cannot pass"]
    fail = []
    if str(pin.get("kind", "")).startswith("MarketPulse.C05.") or "candidate" in str(pin.get("role", "")):
        fail.append("the pin is a receipt or proposal written by this tool; a candidate never pins itself")
    if pin.get("source_fingerprint") is None:
        fail.append("the pin has no source fingerprint (the original G3 anchor is missing)")
    elif pin.get("source_fingerprint_procedure") != SOURCE_PROCEDURE:
        fail.append(f"the pin's fingerprint procedure {pin.get('source_fingerprint_procedure')!r} is not "
                    f"{SOURCE_PROCEDURE!r}: the fingerprints are not comparable")
    elif pin["source_fingerprint"] in digests:
        fail.append("the pinned source fingerprint is a file or key-set digest, not a source fingerprint")
    if pin.get("source_fingerprint") is not None and pin.get("source_fingerprint") != fingerprint:
        fail.append("the candidate source fingerprint does not equal the pinned one")
    return fail


def proposal(scope, inputs, fingerprint, accepted_sha256, keys, profile=PROFILE_PREDECESSOR) -> dict:
    return {"kind": PROPOSAL_KIND, "status": "proposed: needs independent approval; not approved by this tool",
            "approved": False, "approved_by": None,
            "nature": "retrospective checkpoint of the inputs this command consumed; not historical point in time "
                      "and not the original G3 pin, which stays missing",
            "scope": scope.__dict__, "profile": profile, "source_fingerprint_procedure": SOURCE_PROCEDURE,
            "candidate_source_fingerprint": fingerprint,
            "inputs": {k: {"file": v["file"], "sha256": v["sha256"], "consumed": v.get("consumed")}
                       for k, v in inputs.items()},
            "accepted_sha256": accepted_sha256, "keys_sha256": keys,
            "procedure": "docs/c05_retrospective_checkpoint_proposal.md"}


# ---------------------------------------------------------------- the run
def run(*, calendar, identities, source, actions, membership, classification, labels, accepted, columns=None,
        pin=None, out, scope: Scope = SCOPE_C05_V2, profile: str = PROFILE_PREDECESSOR) -> tuple[int, dict]:
    from .gap_study import load_actions
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for n in OUTPUTS:                               # this command's own files only, before any check
        (out / n).unlink(missing_ok=True)
    receipt = {"kind": RECEIPT_KIND, "version": VERSION, "role": "candidate (provenance only)", "accepted": False,
               "acceptance": "only an independent reviewer can accept; this receipt never marks itself accepted",
               "scope": scope.__dict__, "profile": profile}
    inputs = {}
    columns_rec = {"supplied": False, "note": "no column map: the accepted file's own header names were used"}
    try:
        cal, days, pred, inputs["calendar"] = load_calendar(calendar, scope, profile)
        ids, names, inputs["identities"] = load_identities(identities, scope)
        src, inputs["source"] = load_source(source, cal, days, pred, ids)
        try:
            reg = load_actions(actions)
        except (OSError, ValueError) as e:
            raise Refused(f"actions: {e}") from None
        inputs["actions"] = {**reg.source, "register": reg.fingerprint,
                             "consumed": {"events": len(reg.events), "sha256": reg.fingerprint}}
        eligible, inputs["membership"] = load_membership(membership, days, ids)
        cls, inputs["classification"] = load_classification(classification, days, ids)
        sym, inputs["labels"] = load_labels(labels, days, ids, names)
        acc_bytes = _read_bytes(accepted)
        cols = None
        if columns:
            col_bytes = _read_bytes(columns)
            cols = json.loads(col_bytes)
            columns_rec = {"supplied": True, "file": Path(columns).name, "bytes": len(col_bytes),
                           "sha256": hashlib.sha256(col_bytes).hexdigest()}
        pin_obj = json.loads(_read_bytes(pin)) if pin else None
    except (Refused, json.JSONDecodeError) as e:
        receipt.update(status=f"refused: {e}", inputs=inputs, column_map=columns_rec,
                       exact_equivalence={"passed": False, "failures": [f"required evidence missing or invalid: {e}"]})
        (out / "c05_standalone_receipt.json").write_text(json.dumps(receipt, indent=2, default=str), "utf-8")
        return 2, receipt
    accepted_sha = hashlib.sha256(acc_bytes).hexdigest()
    leaked = [k for k, v in inputs.items() if v.get("sha256") == accepted_sha]
    if leaked:
        why = f"the accepted output was given as input {leaked}; reference outputs are never an input"
        receipt.update(status=f"refused: {why}", inputs=inputs,
                       exact_equivalence={"passed": False, "failures": [why]})
        (out / "c05_standalone_receipt.json").write_text(json.dumps(receipt, indent=2, default=str), "utf-8")
        return 2, receipt

    try:
        panel, applied = build_panel(cal, days, pred, ids, src, reg)
    except (Refused, ValueError) as e:
        why = f"required evidence missing or invalid: {e}"
        receipt.update(status=f"refused: {e}", inputs=inputs, exact_equivalence={"passed": False, "failures": [why]})
        (out / "c05_standalone_receipt.json").write_text(json.dumps(receipt, indent=2, default=str), "utf-8")
        return 2, receipt
    fp = source_fingerprint(scope, inputs, profile)
    cells_manifest = rc.write_cells(compute_cells(panel, eligible, cls, sym), out / "cells_ours.csv",
                                    source_fingerprint=fp)
    # the accepted panel is read only now, after our cells exist
    ours, acc = rc.read_cells(out / "cells_ours.csv"), rc.read_cells(Path(accepted), cols)
    register = rc.compare(ours, acc)
    reg_sha = rc.write_register(register, out / "discrepancies.csv")
    keys = rc.keys_sha256(acc)
    digests = {accepted_sha, keys, cells_manifest["sha256"], reg_sha} | {v["sha256"] for v in inputs.values()}
    exact = rc.exact_equivalence(ours, acc, register, pin=pin_obj, accepted_sha256=accepted_sha,
                                 source_fingerprint=fp)
    extra = pin_failures(pin_obj, fingerprint=fp, digests=digests)
    # reconcile's fingerprint line is replaced by the pin checks above; every other failure is kept
    failures = extra + [f for f in exact["failures"] if not f.startswith("input fingerprint")]
    exact = {"passed": not failures, "failures": failures}
    by = {}
    for e in register:
        k = f"{e['kind']}:{e['field']}" if e["field"] else e["kind"]
        by[k] = by.get(k, 0) + 1
    unavailable = {f: sum(1 for r in acc.values() if rc._as_float(r.get(f)) is None)
                   for f in rc.NUMBERS}
    receipt.update(
        status="passed: exact equivalence against the independent pin (acceptance still the reviewer's)"
        if exact["passed"] else "not passed",
        inputs=inputs, corporate_actions=applied,
        arithmetic=ARITHMETIC,
        candidate_source_fingerprint={"procedure": SOURCE_PROCEDURE, "profile": profile, "sha256": fp,
                                      "note": "candidate only: not the original G3 input fingerprint"},
        comparison={"cells_ours": len(ours), "cells_accepted": len(acc), "keys_equal": set(ours) == set(acc),
                    "keys_sha256": keys, "fields_compared": list(rc.IDENTITY + rc.STATES + rc.NUMBERS),
                    "fields_not_present": rc.uncompared(acc), "accepted_unavailable_compared": unavailable,
                    "discrepancies": len(register), "by_field": dict(sorted(by.items())),
                    "category_totals_ours": cells_manifest["category_totals"],
                    "category_totals_accepted": rc._totals(acc)},
        accepted_file={"file": Path(accepted).name, "sha256": accepted_sha},
        column_map=columns_rec,
        pin=None if pin_obj is None else {"file": Path(pin).name, "sha256": hashlib.sha256(_read_bytes(pin)).hexdigest(),
                                          **{k: pin_obj.get(k) for k in ("accepted_sha256", "cells", "keys_sha256",
                                                                         "first_session", "last_session",
                                                                         "source_fingerprint",
                                                                         "source_fingerprint_procedure")}},
        exact_equivalence=exact,
        outputs={"cells_ours.csv": cells_manifest["sha256"], "discrepancies.csv": reg_sha},
        code=code_manifest())
    (out / "retrospective_checkpoint_proposal.json").write_text(
        json.dumps(proposal(scope, inputs, fp, accepted_sha, keys, profile), indent=2, default=str), "utf-8")
    (out / "c05_standalone_receipt.json").write_text(json.dumps(receipt, indent=2, default=str), "utf-8")
    return (0 if exact["passed"] else 1), receipt


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Standalone G3/C05 reproduction from explicit dated inputs "
                                             "(research only; exits 0 only on exact equivalence)")
    for name in ("calendar", "identities", "source", "actions", "membership", "classification", "labels",
                 "accepted"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--profile", required=True, choices=PROFILES,
                    help="start profile: predecessor/1 (one declared predecessor session) or cold-start/1 (none)")
    ap.add_argument("--columns")
    ap.add_argument("--pin")
    ap.add_argument("--out", default="runtime/rulebook/c05_standalone")
    a = ap.parse_args(argv)
    code, r = run(calendar=a.calendar, identities=a.identities, source=a.source, actions=a.actions,
                  membership=a.membership, classification=a.classification, labels=a.labels, accepted=a.accepted,
                  columns=a.columns, pin=a.pin, out=a.out, profile=a.profile)
    print(json.dumps({"status": r.get("status"), "exact_equivalence": r.get("exact_equivalence"),
                      "comparison": {k: v for k, v in (r.get("comparison") or {}).items()
                                     if k in ("cells_ours", "cells_accepted", "keys_equal", "discrepancies")},
                      "candidate_source_fingerprint": (r.get("candidate_source_fingerprint") or {}).get("sha256")},
                     indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
