"""How many observed overnight gaps R5 should require (Track B; research only, never read by `live/`).

R5 sizes a buy so that a stressed overnight gap loses at most 0.5% of the book; the stressed loss is the larger of
8% and the 99th percentile of the last 500 adverse gaps, plus 0.3%. Review 3 added a count rule (MIN_GAP_OBSERVATIONS,
provisionally 450 of 500). The reviewer's point: with 450 to 500 observations the empirical Q99 rests on about the
five largest adverse gaps, and the 50 missing gaps may be exactly the dangerous ones (suspensions, halts, stress).
So the threshold should be chosen by the quality of the risk estimate, not by how many stocks it lets through.

For each threshold in THRESHOLDS this study measures, over every stock-evening with a 500-session span:

  qualified         how many stock-evenings meet the count (the eligibility cost, reported, not the criterion);
  floor_binds       the share where the Q99 is below R5's 8% floor, so the count cannot change the size at all;
  tail_support      how many observations lie at or beyond the Q99 (about 1% of the count: the estimate's base);
  leave_k_out       how far the stressed loss falls when the k largest adverse gaps are removed (k = 1, 2, 3):
                    the estimate's dependence on single events;
  hidden_risk       the worst case the threshold allows: from windows with every gap observed, remove the
                    (500 - threshold) most adverse gaps, as if missingness had fallen exactly on the dangerous days,
                    and measure how far the stressed loss falls and how far the position size rises;
  stress_missing    among the stock-evenings that qualify with gaps missing: the share of missing gaps that fall on
                    market stress days (the index's worst 5% of daily returns in the window) against the 5% expected
                    if missingness were unrelated to stress.

Each figure is a distribution over stock-evenings (median, 90th percentile, maximum). The study reads only gaps
known by each evening (the window ends at the evening). Nothing here changes the engine: the result goes to Arhaan
with a recommendation, and a new threshold would be a new engine version.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path

import numpy as np

from .live import sizing as SZ

ARCHIVED_ACTIONS_KEYS = {"scope", "source_reports", "events"}
_EVENT_FIELDS = ("symbol", "ex_date", "kind", "evidence", "numerator", "denominator", "prior_close", "close")
# Diagnostic fields of the archived C05 action_evidence.json. They are read only to check `factor`; the returns are
# never used (the gap input comes from prices and the register's ratio, not from a stated return).
_ARCHIVED_DIAGNOSTIC = ("factor", "official_return", "old_accepted_return", "corrected_return", "reason",
                        "next_exchange_return")


@dataclass(frozen=True)
class ActionRegister:
    """The audited register (`events`, `fingerprint`) plus where it came from (`source`: file, sha256, format)."""
    events: tuple
    fingerprint: str
    source: dict


def load_actions(path) -> ActionRegister:
    """Load --actions: the versioned register (intelligence.corporate_actions) or, mapped field for field, the
    archived C05 action_evidence.json ({scope, source_reports, events}). The mapping keeps the eight Event fields,
    requires each stated factor to equal numerator/denominator (null for complex and verified_extreme events),
    refuses any other key, and records the file's sha256 with the register fingerprint."""
    from ..intelligence.corporate_actions import VERSION, Event, Registry

    def unique(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError("duplicate key in actions file: " + k)
            out[k] = v
        return out

    data = Path(path).read_bytes()
    raw = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    source = {"file": Path(path).name, "sha256": hashlib.sha256(data).hexdigest()}
    if not isinstance(raw, dict) or set(raw) != ARCHIVED_ACTIONS_KEYS:
        reg = Registry.load(path)
        return ActionRegister(reg.events, reg.fingerprint, {**source, "format": VERSION})
    if not isinstance(raw["events"], list) or not raw["events"]:
        raise ValueError("archived actions file has no events")
    events = []
    for i, v in enumerate(raw["events"]):
        if not isinstance(v, dict):
            raise ValueError(f"archived event {i} is not an object")
        extra = set(v) - set(_EVENT_FIELDS) - set(_ARCHIVED_DIAGNOSTIC)
        if extra:
            raise ValueError(f"archived event {i} has unknown keys: {sorted(extra)}")
        missing = {"symbol", "ex_date", "kind", "evidence"} - set(v)
        if missing:
            raise ValueError(f"archived event {i} lacks {sorted(missing)}")
        if not isinstance(v["evidence"], list):
            raise ValueError(f"archived event {i}: evidence list required")
        fields = {k: v.get(k) for k in _EVENT_FIELDS}
        fields["ex_date"] = date.fromisoformat(v["ex_date"])
        fields["evidence"] = tuple(v["evidence"])
        e = Event(**fields)
        stated = v.get("factor")
        if e.kind == "share_count":
            if type(stated) not in (int, float) or stated != e.factor:
                raise ValueError(f"archived event {i} ({e.symbol} {e.ex_date}): stated factor {stated!r} "
                                 f"is not numerator/denominator {e.factor!r}")
        elif stated is not None:
            raise ValueError(f"archived event {i} ({e.symbol} {e.ex_date}): a {e.kind} event carries no factor")
        events.append(e)
    reg = Registry(tuple(events))
    return ActionRegister(reg.events, reg.fingerprint,
                          {**source, "format": "C05 action_evidence.json (archived)", "scope": raw["scope"],
                           "events": len(events), "mapped_to": VERSION})


THRESHOLDS = (450, 475, 490, 500)
LEAVE_OUT = (1, 2, 3)
STRESS_SHARE = 0.05


def _stats(x) -> dict:
    x = np.asarray([v for v in x if np.isfinite(v)], float)
    if not x.size:
        return {"n": 0, "median": None, "p90": None, "max": None}
    return {"n": int(x.size), "median": float(np.median(x)), "p90": float(np.quantile(x, 0.9)),
            "max": float(x.max())}


def _loss(adverse: np.ndarray) -> float:
    """R5's stressed loss from a set of adverse gaps (positive numbers are losses)."""
    tail = float(np.quantile(adverse, SZ.GAP_QUANTILE, method="linear"))
    return max(SZ.LOSS_FLOOR, tail) + SZ.COST_ALLOWANCE


def _stress_days(index_ret: np.ndarray, end: int) -> tuple[np.ndarray, np.ndarray]:
    """([GAP_WINDOW] stress, [GAP_WINDOW] classifiable): the window's market stress days (index daily return at or
    below the window's STRESS_SHARE quantile) and the days whose index return is known at all. Ties at the cut and
    missing index days make the real stress share differ from STRESS_SHARE, so the expected baseline is taken from
    these masks, never from the nominal 5%."""
    w = np.asarray(index_ret[max(0, end - SZ.GAP_WINDOW + 1):end + 1], float)
    out, valid = np.zeros(SZ.GAP_WINDOW, bool), np.zeros(SZ.GAP_WINDOW, bool)
    ok = np.isfinite(w)
    if ok.sum() < 20:
        return out, valid
    cut = np.quantile(w[ok], STRESS_SHARE)
    out[SZ.GAP_WINDOW - w.size:] = ok & (w <= cut)
    valid[SZ.GAP_WINDOW - w.size:] = ok
    return out, valid


def study(gaps: np.ndarray, index_ret: np.ndarray, rows=None, thresholds=THRESHOLDS, step: int = 1) -> dict:
    """The study over [T, N] overnight gaps and [T] index daily returns, for the evenings in `rows` (default: every
    row with 500 sessions before it), every `step`-th evening."""
    g = np.asarray(gaps, float)
    T, N = g.shape
    rows = range(SZ.GAP_WINDOW - 1, T, step) if rows is None else rows
    per = {k: {"qualified": 0, "floor": 0, "support": [], "loo": {j: [] for j in LEAVE_OUT}, "hidden_loss": [],
               "hidden_size": [], "missing": 0, "missing_on_stress": 0, "expected_on_stress": 0.0,
               "missing_unclassified": 0} for k in thresholds}
    spans = 0
    for t in rows:
        stress, valid = _stress_days(index_ret, t)
        base_share = stress.sum() / valid.sum() if valid.any() else np.nan   # this window's real stress share
        for j in range(N):
            w = g[t - SZ.GAP_WINDOW + 1:t + 1, j] if t >= SZ.GAP_WINDOW - 1 else g[:t + 1, j]
            if SZ.gap_history(w) < SZ.GAP_WINDOW:
                continue
            spans += 1
            known = np.isfinite(w)
            n = int(known.sum())
            adverse = np.sort(-w[known])
            full = n == SZ.GAP_WINDOW
            base = _loss(adverse) if n else np.nan
            for k in thresholds:
                r = per[k]
                if full and k < SZ.GAP_WINDOW:
                    cut = adverse[:k]                 # keep the k least adverse: the 500 - k worst went missing
                    hidden = _loss(cut)
                    r["hidden_loss"].append((base - hidden) / base)
                    r["hidden_size"].append(base / hidden - 1.0)      # stressed-risk amount is 1 / loss
                if n < k:
                    continue
                r["qualified"] += 1
                q = np.quantile(adverse, SZ.GAP_QUANTILE, method="linear")
                r["support"].append(int((adverse >= q).sum()))
                r["floor"] += int(q < SZ.LOSS_FLOOR)
                for m in LEAVE_OUT:
                    if n - m > 1:
                        r["loo"][m].append((base - _loss(adverse[:-m])) / base)
                miss = ~known
                if miss.any():
                    m_ok = miss & valid                   # a missing gap on a day without an index return
                    r["missing_unclassified"] += int((miss & ~valid).sum())   # cannot be called stress or not
                    r["missing"] += int(m_ok.sum())
                    r["missing_on_stress"] += int((m_ok & stress).sum())
                    if np.isfinite(base_share):
                        r["expected_on_stress"] += m_ok.sum() * base_share
    out = {"stock_evenings_with_span": spans, "stress_quantile": STRESS_SHARE, "thresholds": {}}
    for k in thresholds:
        r = per[k]
        out["thresholds"][k] = {
            "qualified": r["qualified"],
            "qualified_share": r["qualified"] / spans if spans else None,
            "floor_binds_share": r["floor"] / r["qualified"] if r["qualified"] else None,
            "tail_support": _stats(r["support"]),
            "leave_k_out_loss_drop": {m: _stats(v) for m, v in r["loo"].items()},
            "hidden_risk_loss_drop": _stats(r["hidden_loss"]) if k < SZ.GAP_WINDOW else None,
            "hidden_risk_size_increase": _stats(r["hidden_size"]) if k < SZ.GAP_WINDOW else None,
            "missing_gaps": r["missing"],
            "missing_on_stress_share": (r["missing_on_stress"] / r["missing"]) if r["missing"] else None,
            "missing_on_stress_expected_share": (r["expected_on_stress"] / r["missing"]) if r["missing"] else None,
            "missing_on_stress_ratio": (r["missing_on_stress"] / r["expected_on_stress"])
            if r["expected_on_stress"] > 0 else None,
            "missing_unclassified": r["missing_unclassified"],
        }
    out["note"] = ("loss drops and size increases are fractions; hidden risk is the worst case each threshold "
                   "allows (missing gaps falling on the most adverse days); the stress baseline is each window's real "
                   "share of stress days among days with a known index return (ties and missing index days move "
                   "it off 5%); a ratio well above 1 means missingness clusters in stress and a lower count hides "
                   "risk; missing gaps on days without an index return are counted apart, unclassified")
    return out


# ---------------------------------------------------------------- MarketPulse.gap/1 qualified input
GAP1 = "MarketPulse.gap/1"
GAP1_COLUMNS = ("session", "security_id", "symbol", "status", "comparison", "F20_gap_log", "comparable_simple_gap")
# The C05 package aligns the two gap expressions within 1e-12 (README, overlap findings); the same bound decides
# whether our gap equals the corpus value. Rounding differences are about 1e-17 for gaps under 1.
GAP1_VALUE_TOL = 1e-12


def load_gap1(csv_path, acceptance_path) -> dict:
    """Read and verify a MarketPulse.gap/1 corpus against its acceptance record. Fails closed (ValueError) unless:
    the record names the contract, research only, no trade authority; the file's SHA-256 is the one recorded
    (the .gz digest for a .gz file, then the uncompressed digest); every key is unique and the row count and the
    comparison counts are the recorded ones; only "equivalent" rows carry a value, and there the simple gap is
    expm1 of the F20 log to the recorded precision plus one rounding unit; every other row carries no value at all
    (never zero, never the raw gap). Returns {"records": {(session, security_id): (comparison, symbol, gap)},
    gap NaN where unavailable, "source", "verified"}."""
    import csv
    import gzip
    import hashlib
    import io
    import json
    import math
    from pathlib import Path

    acc = json.loads(Path(acceptance_path).read_text(encoding="utf-8"))
    src = acc.get("source") or {}
    if acc.get("contract") != GAP1 or src.get("format") != GAP1:
        raise ValueError(f"not a {GAP1} acceptance record")
    if src.get("research_only") is not True or src.get("trade_authority") is not False:
        raise ValueError("the corpus must be research only with no trade authority")
    data = Path(csv_path).read_bytes()
    if str(csv_path).endswith(".gz"):
        if hashlib.sha256(data).hexdigest() != src.get("sha256"):
            raise ValueError("the compressed corpus does not match the acceptance record's sha256")
        data = gzip.decompress(data)
    if hashlib.sha256(data).hexdigest() != src.get("sha256_uncompressed"):
        raise ValueError("the corpus does not match the acceptance record's sha256_uncompressed")
    rd = csv.DictReader(io.StringIO(data.decode("utf-8")))
    missing = [c for c in GAP1_COLUMNS if c not in (rd.fieldnames or ())]
    if missing:
        raise ValueError(f"the corpus lacks columns {missing}")
    tol = float((acc.get("verified") or {}).get("max_abs_expm1_vs_simple", 0.0))
    records, status, counts, worst = {}, {}, {}, 0.0
    for row in rd:
        key = (row["session"], row["security_id"])
        if key in records:
            raise ValueError(f"the corpus repeats {key}")
        kind = row["comparison"]
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "equivalent":
            lg, g = float(row["F20_gap_log"]), float(row["comparable_simple_gap"])
            if not (math.isfinite(lg) and math.isfinite(g) and g > -1.0):
                raise ValueError(f"{key}: an equivalent row needs a finite log and simple gap")
            d = abs(math.expm1(lg) - g)
            if d > tol + math.ulp(abs(g)):
                raise ValueError(f"{key}: simple gap is not expm1 of the F20 log ({d:.3g})")
            worst = max(worst, d)
        else:
            if row["F20_gap_log"].strip() or row["comparable_simple_gap"].strip():
                raise ValueError(f"{key}: a {kind} row must carry no value (no zero, no raw gap)")
            g = math.nan
        records[key] = (kind, row["symbol"], g)
        status[key] = row["status"]
    if len(records) != src.get("rows"):
        raise ValueError(f"the corpus has {len(records)} rows, the record says {src.get('rows')}")
    for name, want in (("source", src.get("counts")), ("verified", (acc.get("verified") or {}).get("counts"))):
        if want is not None and counts != want:
            raise ValueError(f"comparison counts {counts} differ from the record's {name} counts {want}")
    return {"records": records, "status": status, "counts": counts,
            "source": {k: src.get(k) for k in ("file", "sha256", "sha256_uncompressed", "rows", "membership")},
            "verified": {"rows": len(records), "counts": counts, "max_abs_expm1_vs_simple": worst,
                         "acceptance_supersedes": acc.get("supersedes")}}


def _gap1_cells(panel, g1):
    """[(t, j, key, comparison, gap)] for each corpus key, located by (session, security id), falling back to the
    dated symbol when the panel's ids are symbols; keys the panel lacks get t = j = None."""
    row = {d.isoformat(): t for t, d in enumerate(panel.sessions)}
    col = {str(sid): j for j, sid in enumerate(panel.ids)}
    sym = np.asarray(panel.symbol, dtype=object)
    out = []
    for key, (kind, symbol, g) in g1["records"].items():
        t, j = row.get(key[0]), col.get(key[1])
        if t is not None and j is None:
            hit = [k for k in range(panel.N) if sym[t, k] == symbol]
            j = hit[0] if len(hit) == 1 else None
        out.append((t, j, key, kind, g))
    return out


def check_gap1(ours, panel, g1, tol: float = GAP1_VALUE_TOL) -> dict:
    """Our gap input against the corpus, key by key. Passes only when every corpus key is in the panel, every
    equivalent gap is ours to `tol`, and every unavailable or share-reset key is unknown in ours."""
    ours = np.asarray(ours, float)
    res = {"matched": 0, "value_mismatch": [], "ours_known_where_unavailable": [],
           "ours_unknown_where_equivalent": [], "not_in_panel": [], "max_abs_difference": 0.0}
    by_kind = {}
    for t, j, key, kind, g in _gap1_cells(panel, g1):
        if t is None or j is None:
            res["not_in_panel"].append(key)
            continue
        x = ours[t, j]
        if kind == "equivalent":
            if not np.isfinite(x):
                res["ours_unknown_where_equivalent"].append(key)
                continue
            d = abs(x - g)
            res["max_abs_difference"] = max(res["max_abs_difference"], float(d))
            if d > tol:
                res["value_mismatch"].append((key, float(x), g))
                continue
            res["matched"] += 1
        elif np.isfinite(x):
            res["ours_known_where_unavailable"].append((key, kind, float(x)))
            continue
        by_kind[kind] = by_kind.get(kind, 0) + 1
    res["agreeing_by_comparison"] = {"equivalent": res["matched"], **by_kind}
    bad = ("value_mismatch", "ours_known_where_unavailable", "ours_unknown_where_equivalent", "not_in_panel")
    res["passed"] = not any(res[k] for k in bad)
    for k in bad:
        res[k] = {"count": len(res[k]), "first": [list(map(str, v)) if isinstance(v, tuple) else v
                                                   for v in res[k][:20]]}
    res["tolerance"] = tol
    return res


def index_returns(panel, name: str | None = None) -> np.ndarray:
    """[T] daily log returns of the panel's index (the first one when no name is given)."""
    closes = panel.index_close
    if not closes:
        return np.full(panel.T, np.nan)
    c = np.asarray(closes[name] if name else next(iter(closes.values())), float)
    out = np.full(c.shape, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out[1:] = np.log(c[1:] / c[:-1])
    return out


# ---------------------------------------------------------------- command line (runs on Arhaan's PC)
def add_f20_arguments(ap):
    """The qualified F20 input's arguments (f20.py), shared by this CLI and research_run."""
    ap.add_argument("--history-start", type=_date, help="declared start of the research history (F20 context): "
                                                         "its first session has no admitted predecessor")
    ap.add_argument("--eligibility", help="dated eligibility CSV (session, security_id, eligible[, received_at])")
    ap.add_argument("--eligibility-c05", help="C05 package accepted_math_inputs.npz (with --identity)")
    ap.add_argument("--identity", help="C05 package identity.csv")


def f20_eligibility(ap, a):
    """The eligibility evidence the arguments name, or None; argparse errors on an inconsistent set."""
    from . import f20
    if a.eligibility and a.eligibility_c05:
        ap.error("give one of --eligibility or --eligibility-c05")
    if a.eligibility_c05 and not a.identity:
        ap.error("--eligibility-c05 needs --identity")
    have = a.eligibility or a.eligibility_c05
    if bool(have) != bool(a.history_start):
        ap.error("the qualified F20 input needs both dated eligibility and --history-start")
    if a.gap1 and not have:
        ap.error("--gap1 compares the qualified F20 input: give dated eligibility and --history-start")
    if not have:
        return None
    return f20.load_eligibility_csv(a.eligibility) if a.eligibility else f20.load_eligibility_c05(
        a.eligibility_c05, a.identity)


def clear_outputs(*paths):
    """Remove this run's own output files before any work, so a run that fails or is refused can never leave an
    earlier successful run's report or equity curve looking like its own output. Only the named files go."""
    from pathlib import Path
    for p in paths:
        Path(p).unlink(missing_ok=True)


def add_replay_gap_arguments(ap):
    """--actions, --gap1, --gap1-acceptance and the F20 arguments, for the replay and challenger CLIs."""
    ap.add_argument("--actions", help="audited corporate-action register JSON (intelligence.corporate_actions, "
                                      "or the archived C05 action_evidence.json)")
    ap.add_argument("--gap1", help="MarketPulse.gap/1 corpus, compared only")
    ap.add_argument("--gap1-acceptance", help="its acceptance record")
    add_f20_arguments(ap)


def replay_gap_binding(ap, a, con, panel, report_path):
    """(panel, actions, binding or None, f20 report or None) for a research replay CLI. With dated eligibility the
    qualified F20 input is bound or the run stops (SystemExit, the refusal written to `report_path`); without it
    the replay uses the legacy kernel and its receipt says unqualified."""
    import json
    from pathlib import Path

    from . import f20, pit
    if bool(a.gap1) != bool(a.gap1_acceptance):
        ap.error("--gap1 and --gap1-acceptance go together")
    elig = f20_eligibility(ap, a)
    actions = load_actions(a.actions) if a.actions else None
    if actions is not None:
        panel = pit.apply_actions(panel, actions)[0]
    if elig is None:
        return panel, actions, None, None
    g1 = load_gap1(a.gap1, a.gap1_acceptance) if a.gap1 else None
    _q, b, qual = f20.qualify(con, panel, elig, a.history_start, actions, g1)
    if b is None:
        why = f"not run: the F20 input was refused ({qual['binding']['refused']})"
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        Path(report_path).write_text(json.dumps({"status": why, "gap_input_consumed": None, "f20": qual},
                                                indent=2, default=str), encoding="utf-8")
        raise SystemExit(f"{why}; see {report_path}")
    return panel, actions, b, qual


def _date(text):
    import datetime as dt
    return dt.date.fromisoformat(text)


def main(argv=None):
    import argparse
    import json
    from pathlib import Path

    import duckdb

    from . import f20, pit
    from .live import tide
    ap = argparse.ArgumentParser(description="R5 gap-count threshold study (research only)")
    ap.add_argument("--db", default="data/research/rulebook.duckdb")
    ap.add_argument("--as-of", type=_date, required=True)
    ap.add_argument("--sessions", type=int, default=1500)
    ap.add_argument("--step", type=int, default=1, help="study every n-th evening (1, every eligible evening, "
                                                         "for an acceptance run; larger only to explore)")
    ap.add_argument("--out", default="runtime/rulebook/gap_study.json")
    ap.add_argument("--actions", help="audited corporate-action register JSON (intelligence.corporate_actions, "
                                      "or the archived C05 action_evidence.json)")
    ap.add_argument("--gap1", help="MarketPulse.gap/1 corpus (gap_comparison.csv or .csv.gz), compared only")
    ap.add_argument("--gap1-acceptance", help="its acceptance record (gap_corpus_acceptance.json)")
    add_f20_arguments(ap)
    a = ap.parse_args(argv)
    clear_outputs(a.out)                                   # a failed run leaves no earlier report behind
    if bool(a.gap1) != bool(a.gap1_acceptance):
        ap.error("--gap1 and --gap1-acceptance go together")
    elig = f20_eligibility(ap, a)
    con = duckdb.connect(a.db, read_only=True)
    panel = pit.load(con, a.as_of, a.sessions)
    actions = load_actions(a.actions) if a.actions else None
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if elig is None:
        gaps = SZ.panel_gaps(panel, actions)
        label, qual = "unqualified: legacy gap kernel, no qualified F20 input", None
        consumed = f20.legacy_receipt(gaps, panel)
    else:
        g1 = load_gap1(a.gap1, a.gap1_acceptance) if a.gap1 else None
        if actions is not None and panel.register is None:
            panel = pit.apply_actions(panel, actions)[0]
        _q, b, qual = f20.qualify(con, panel, elig, a.history_start, actions, g1)
        if b is None:
            label = f"not run: the F20 input was refused ({qual['binding']['refused']})"
            out.write_text(json.dumps({"status": label, "gap_input_consumed": None, "f20": qual}, indent=2,
                                      default=str), encoding="utf-8")
            raise SystemExit(f"{label}; see {a.out}")
        gaps, consumed = b.gaps, b.receipt                 # the study's own qualified gaps; never the corpus
        label = ("qualified: independent F20 gaps match the gap/1 corpus before any overlay" if g1 is not None
                 else "unqualified: F20 gaps without a corpus comparison")
    rep = study(gaps, index_returns(panel, tide.INDEX if tide.INDEX in panel.index_close else None),
                step=a.step)
    rep["status"] = label
    rep["gap_input_consumed"] = consumed
    rep["legacy_gap_audit"] = SZ.gap_input_audit(panel, actions)
    if qual is not None:
        rep["f20"] = qual
    out.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(label)
    print(json.dumps(rep["thresholds"], indent=2))


if __name__ == "__main__":
    main()
