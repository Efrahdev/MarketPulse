"""Decision journal (plan B1): every candidate at every decision, insert-only, with what the screen showed.

A decision is one nightly Short-term strategy run (`strategy`, nse/strategy.py) or one published Rotation reading
(`rotation`, intelligence/engine.py: the daily generation's newest row and each intraday reading). Each decision
records the session, decision time, data cut-off (the newest observation used), feed revision (a fingerprint of the
inputs' content), calculation version, settings hash, build and git commit, the counts the screen showed and the
sha256 of what it was served. Each candidate row records the instrument (NSE cash: futures data is evidence only,
plan B2), side, stage reached, reasons, feature values and data coverage.

Stages, and the six counts every decision carries (COUNTS):
  selected   strategy: passed every test (qualified or further)    rotation: on the shortlist
  rejected   strategy: failed a test, no cash veto                 rotation: qualified, cut by a cap
  vetoed     strategy: a cash veto (data, results, conflict, ...)  rotation: fading or extended
  pending    strategy: a setup that has not triggered              rotation: on the live list, waiting to enter
  filled     strategy: the previous evening's hypothetical plans filled at this session's open (plan B3);
             rotation: null (no execution)
  unfilled   strategy: those plans not filled under the execution rule; rotation: null
Rotation also keeps `observed` (early observation: shown, never shortlisted) and the live list's other members
(`live`, `removed`); they are recorded but are not among the six counts.

Counts come from the reply the screen is served (`strategy_screen_counts`, `rotation_screen_counts`); `record`
refuses a decision whose candidate rows give different counts, so the journal cannot disagree with the screen.

Tables (schema `journal`), insert-only: a decision is written once and never rewritten; a later reading is a new
decision. When a Rotation reading's candidates are exactly those of the session's previous reading, only the
decision row is written, pointing at the decision that holds the rows (`candidates_from`).
  journal.decision   (decision_id)                        one row per decision
  journal.candidate  (decision_id, symbol, side, detail)  one row per candidate; detail = playbook, or the list
  journal.outcome    (decision_id, symbol, side, detail, kind)  written later, never by changing a decision:
                     fills with the morning execution record (plan B3), returns from the one price kernel (A2)
"""
from __future__ import annotations

from datetime import date, datetime
import hashlib
import json
import math

DDL = """
CREATE SCHEMA IF NOT EXISTS journal;
CREATE TABLE IF NOT EXISTS journal.decision (
    decision_id VARCHAR PRIMARY KEY, product VARCHAR NOT NULL, session DATE NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL, data_cutoff TIMESTAMPTZ, feed_revision VARCHAR, calc_version VARCHAR,
    settings_hash VARCHAR, build VARCHAR, git_commit VARCHAR, counts VARCHAR NOT NULL, screen_sha256 VARCHAR,
    candidates_sha256 VARCHAR NOT NULL, candidates_from VARCHAR NOT NULL, detail VARCHAR
);
CREATE TABLE IF NOT EXISTS journal.candidate (
    decision_id VARCHAR NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL, detail VARCHAR NOT NULL,
    instrument VARCHAR NOT NULL, stage VARCHAR NOT NULL, state VARCHAR, reasons VARCHAR, features VARCHAR,
    coverage DOUBLE,
    PRIMARY KEY (decision_id, symbol, side, detail)
);
CREATE TABLE IF NOT EXISTS journal.outcome (
    decision_id VARCHAR NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL, detail VARCHAR NOT NULL,
    kind VARCHAR NOT NULL, observed_at TIMESTAMPTZ NOT NULL, value DOUBLE, payload VARCHAR,
    PRIMARY KEY (decision_id, symbol, side, detail, kind)
);
"""
PRODUCTS = ("strategy", "rotation")
COUNTS = ("selected", "rejected", "vetoed", "pending", "filled", "unfilled")
STAGES = ("selected", "rejected", "vetoed", "pending", "observed", "live", "removed")
INSTRUMENT = "NSE cash"


def ensure(db):
    db.execute(DDL)


def _clean(x):
    """JSON-safe: numpy scalars to Python, NaN and infinities to None, dates to ISO text."""
    if hasattr(x, "item") and not isinstance(x, (list, dict, str)):
        try:
            x = x.item()
        except (AttributeError, ValueError):
            pass
    if isinstance(x, float):
        return None if not math.isfinite(x) else x
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


def canonical(value) -> str:
    return json.dumps(_clean(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(value) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def counts_of(candidates: list[dict], executions: list[dict] | None = None) -> dict:
    """The six counts from candidate rows and, for the strategy, the morning execution records made in this run
    (plan B3: the previous evening's hypothetical plans at this session's open). Without executions (Rotation has
    none) filled and unfilled are null."""
    out = {k: sum(1 for c in candidates if c["stage"] == k) for k in COUNTS[:4]}
    if executions is None:
        return {**out, "filled": None, "unfilled": None}
    filled = sum(1 for e in executions if e.get("filled"))
    return {**out, "filled": filled, "unfilled": len(executions) - filled}


def decision_id(product: str, session, key) -> str:
    return f"{product}:{session}:{sha256(key)[:16]}"


def record(db, *, product: str, session, decided_at: datetime, candidates: list[dict], screen_counts: dict,
           data_cutoff=None, feed_revision=None, calc_version=None, settings_hash=None, build=None, commit=None,
           screen=None, detail=None, decision_key=None, own_transaction=True, executions=None) -> str:
    """Write one decision and its candidates (insert-only) and return its id. `screen_counts`: the counts computed
    from the reply the screen is served; the candidate rows must give exactly the same, or nothing is written.
    `decision_key` makes the id deterministic, so the same reading served twice (a restart) is written once.
    `own_transaction=False` when the caller already holds a transaction (the nightly strategy run)."""
    if product not in PRODUCTS:
        raise ValueError(f"unknown product {product!r}")
    rows = [_clean(c) for c in candidates]
    for c in rows:
        if c["stage"] not in STAGES:
            raise ValueError(f"unknown stage {c['stage']!r}")
    mine = counts_of(rows, executions)
    theirs = {k: screen_counts.get(k) for k in COUNTS}
    if mine != theirs:
        raise ValueError(f"journal does not reconcile with the screen: candidates {mine}, screen {theirs}")
    ensure(db)
    key = decision_key if decision_key is not None else [product, str(session), decided_at.isoformat()]
    did = decision_id(product, session, key)
    if db.execute("SELECT 1 FROM journal.decision WHERE decision_id = ?", [did]).fetchone():
        return did
    rows.sort(key=lambda c: (c["symbol"], c.get("side") or "", c.get("detail") or ""))
    body = [{k: c.get(k) for k in ("symbol", "side", "detail", "stage", "state", "reasons", "features", "coverage")}
            for c in rows]
    cand_sha = sha256(body)
    previous = db.execute("""SELECT candidates_sha256, candidates_from FROM journal.decision
                             WHERE product = ? AND session = ? ORDER BY decided_at DESC LIMIT 1""",
                          [product, session]).fetchone()
    source = previous[1] if previous and previous[0] == cand_sha else did
    if own_transaction:
        db.execute("BEGIN TRANSACTION")
    try:
        db.execute("INSERT INTO journal.decision VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   [did, product, session, decided_at, data_cutoff, feed_revision, calc_version,
                    settings_hash, build, commit, canonical(theirs), None if screen is None else sha256(screen),
                    cand_sha, source, None if detail is None else canonical(detail)])
        if source == did and body:
            import pandas as pd   # one INSERT ... SELECT: a row-by-row executemany took about 20 ms a reading
            frame = pd.DataFrame(
                [[did, c["symbol"], c.get("side") or "long", c.get("detail") or "", INSTRUMENT, c["stage"],
                  c.get("state"), canonical(c.get("reasons") or []), canonical(c.get("features") or {}),
                  None if c.get("coverage") is None else float(c["coverage"])] for c in body],
                columns=["decision_id", "symbol", "side", "detail", "instrument", "stage", "state", "reasons",
                         "features", "coverage"])
            db.register("_journal_rows", frame)
            try:
                db.execute("INSERT INTO journal.candidate SELECT decision_id, symbol, side, detail, instrument, stage, "
                           "state, reasons, features, CAST(coverage AS DOUBLE) FROM _journal_rows")
            finally:
                db.unregister("_journal_rows")
        if own_transaction:
            db.execute("COMMIT")
    except Exception:
        if own_transaction:
            db.execute("ROLLBACK")
        raise
    return did


def record_outcome(db, decision_id: str, symbol: str, side: str, detail: str, kind: str, observed_at: datetime,
                   value=None, payload=None) -> bool:
    """Add a later outcome to a candidate (insert-only). False if that outcome is already recorded."""
    ensure(db)
    if not db.execute("SELECT 1 FROM journal.decision WHERE decision_id = ?", [decision_id]).fetchone():
        raise KeyError(decision_id)
    if db.execute("SELECT 1 FROM journal.outcome WHERE decision_id=? AND symbol=? AND side=? AND detail=? AND kind=?",
                  [decision_id, symbol, side, detail, kind]).fetchone():
        return False
    db.execute("INSERT INTO journal.outcome VALUES (?,?,?,?,?,?,?,?)",
               [decision_id, symbol, side, detail, kind, observed_at, value,
                None if payload is None else canonical(payload)])
    return True


def candidates(db, decision_id: str) -> list[dict]:
    """The candidate rows of a decision, following `candidates_from`."""
    src = db.execute("SELECT candidates_from FROM journal.decision WHERE decision_id = ?", [decision_id]).fetchone()
    if not src:
        raise KeyError(decision_id)
    cur = db.execute("""SELECT symbol, side, detail, instrument, stage, state, reasons, features, coverage
                        FROM journal.candidate WHERE decision_id = ? ORDER BY symbol, side, detail""", [src[0]])
    names = [d[0] for d in cur.description]
    out = []
    for row in cur.fetchall():
        c = dict(zip(names, row))
        c["reasons"], c["features"] = json.loads(c["reasons"]), json.loads(c["features"])
        out.append(c)
    return out


# ---- the Short-term strategy ---------------------------------------------------------------------------------

STRATEGY_FEATURES = ("conviction", "side_threshold", "energy", "absorption", "sponsorship", "ignition", "phase",
                     "tide", "entry", "stop", "target1", "rr", "p", "p_low", "break_even", "ev_r", "shares",
                     "notional_rupees", "risk_rupees", "event_state", "conviction_weights")


def strategy_stage(card: dict) -> str:
    """The stage a strategy candidate reached, from its card (nse/strategy.card)."""
    if card.get("decision") in ("act", "frozen", "watch"):
        return "selected"
    if card.get("veto"):
        return "vetoed"
    if card.get("stage") == "setup":
        return "pending"
    return "rejected"


def strategy_candidates(cards: list[dict]) -> list[dict]:
    out = []
    for k in cards:
        reasons = [x for x in (k.get("reject_reason"), k.get("veto"), k.get("not_executed")) if x]
        out.append({"symbol": k["symbol"], "side": k.get("side") or "long", "detail": k.get("playbook") or "",
                    "stage": strategy_stage(k), "state": k.get("state"),
                    "reasons": list(dict.fromkeys(reasons)) + list(k.get("futures_flags") or []),
                    "features": {f: k.get(f) for f in STRATEGY_FEATURES}, "coverage": k.get("conviction_coverage")})
    return out


def strategy_screen_counts(snap: dict) -> dict:
    """The six counts from the strategy reply the screen is served (strategy_latest.json); filled and unfilled from
    its morning execution records ("executions", plan B3), null in a reply that has none."""
    watch, rejected = snap.get("watch") or [], snap.get("rejected") or []
    ex = snap.get("executions")
    return {"selected": len(snap.get("act") or []) + sum(1 for k in watch if k.get("decision") in ("frozen", "watch")),
            "rejected": sum(1 for k in rejected if not k.get("veto")),
            "vetoed": sum(1 for k in rejected if k.get("veto")),
            "pending": sum(1 for k in watch if k.get("stage") == "setup"),
            "filled": None if ex is None else sum(1 for e in ex if e.get("filled")),
            "unfilled": None if ex is None else sum(1 for e in ex if not e.get("filled"))}


# ---- the Rotation shortlist ----------------------------------------------------------------------------------

ROTATION_FEATURES = ("momentum", "participation", "entry_quality", "risk", "data_coverage", "rs5_pct", "rs20_pct",
                     "peer_rs20_pct", "acceleration_pct", "extension_atr", "group_emergence", "group_momentum",
                     "group_state", "label", "pool_rank", "shortlisted", "cap")
ROTATION_STAGE = {"emerging": None, "leadership": None, "fading": "vetoed", "extended": "vetoed",
                  "early_observation": "observed"}


def rotation_candidates(sel: dict, live: dict | None) -> list[dict]:
    """Candidate rows for one Rotation reading: every stock in a selection bucket (detail "selection") and every
    member of the live list (detail "live")."""
    out = []
    shortlist = set(sel["shortlist"])
    for r in sel["rows"]:
        if r["bucket"] is None:
            continue
        stage = ROTATION_STAGE[r["bucket"]] or ("selected" if r["symbol"] in shortlist else "rejected")
        reasons = [c for c in r["reasons"] if c.startswith(("not_", "fading_", "extended_", "futures_flag_"))]
        if stage == "rejected" and r.get("cap"):
            reasons.append(r["cap"])
        out.append({"symbol": r["symbol"], "side": "long", "detail": "selection", "stage": stage,
                    "state": r["bucket"], "reasons": reasons,
                    "features": {f: r.get(f) for f in ROTATION_FEATURES}, "coverage": r.get("data_coverage")})
    for m in (live or {}).get("live") or []:
        status = m.get("status")
        stage = "pending" if status == "pending" else "removed" if status == "removed" else "live"
        out.append({"symbol": m["symbol"], "side": "long", "detail": "live", "stage": stage, "state": status,
                    "reasons": [m["reason"]] if m.get("reason") else [],
                    "features": {k: m.get(k) for k in ("bucket", "momentum", "base_momentum", "entered_at")},
                    "coverage": None})
    return out


def rotation_screen_counts(sel: dict, live: dict | None) -> dict:
    """The six counts from the Rotation reply the screen is served (board.workspace "candidates")."""
    counts = sel["counts"]
    return {"selected": len(sel["shortlist"]), "rejected": len(sel["capped"]),
            "vetoed": counts.get("fading", 0) + counts.get("extended", 0),
            "pending": sum(1 for m in (live or {}).get("live") or [] if m.get("status") == "pending"),
            "filled": None, "unfilled": None}


def rotation_screen(sel: dict, live: dict | None) -> dict:
    """The parts of the workspace reply the counts are read from (hashed into screen_sha256)."""
    return {"shortlist": sel["shortlist"], "capped": sel["capped"], "counts": sel["counts"],
            "funnel": [{k: f[k] for k in ("stage", "count")} for f in sel["funnel"]],
            "live": (live or {}).get("live") or []}
