"""The nightly rulebook run and the paper log (build plan step 29).

Each evening, after the app's own nightly import, this run:
  1. refreshes the research database from the same downloaded files (only files not loaded yet; the clean
     tables are rebuilt only when something new was loaded), and imports the restriction and carry inbox
     files (data/nse/inbox/rulebook: sec_list_, asm_, gsm_, board_meetings_, tbill91_, corporate_actions_);
  2. summarises today's intraday futures OI from the app database (step 28) while the app holds it;
  3. carries the paper book forward: the book stored after the last evening (rb.paper_ledger) fills that
     evening's frozen orders at today's open and decides tonight with the live engine (replay.walk(state=)). The
     operational book is never rebuilt from a replay (review P0.2); only the first evening of an era, or an era
     started before the ledger existed, takes its book from the replay, and says so;
  4. separately re-walks the whole era on tonight's data (research replay) and checks that every earlier frozen
     evening is decided the same way; a difference (a corrected bhavcopy, a coverage change, an input received
     late) is logged as a restatement under R10, the frozen record is left alone, and the payload says whether
     the replay would have decided tonight differently from the ledger;
  5. freezes tonight's order sheet (rb.freeze; the 23:59 IST deadline is read from the clock at the moment of the
     freeze, review P0.3), stores the book after tonight once, and publishes the evening for the dashboard;
  6. runs the challenger and control books over the same paper evenings, with the promotion report, and
     freezes and publishes that too.

The paper era. The first nightly run under an engine version starts an era: its first paper evening is that
session, and its panel always starts WARMUP analysis sessions before it. Because every lens is causal (the
prefix test in test_rulebook_replay), the panel of a later night is the earlier night's panel plus rows, so
with unchanged data the research replay reproduces every earlier evening and the ledger's book exactly; tests
check both. A new engine version (any rule change, R10) starts a new era with its own 6-month clock.

Speed. The kernels cost grows with the panel's length and width. Columns never tracked on any row are dropped
before the kernels run (they are excluded from every kernel already; a test checks the result is identical).
The run times each stage and reports when the evening's work went past BUDGET_SECONDS; the plan's budget is 60
seconds on the laptop, which only Arhaan's PC can measure on real data.

Failure. Nothing here may stop the app's nightly import: `from_pipeline` catches every error, writes the
reason to runtime/rulebook/nightly.json and rb.nightly_log, and leaves the last published evening as it was;
the signals API reports it as stale with the reason.

Paper only: no order ever leaves this process.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import os
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import api, hashing, intraday_oi, kernels, replay
from .live import order_sheet, tide as TD

WARMUP = TD.VOL_HISTORY + TD.VOL_WINDOW + 20     # 540 analysis sessions before the first paper evening
BUDGET_SECONDS = 60.0
NOT_CONFIRMED = "not executable: frozen, but its durability was never confirmed before 23:59 IST"
COMMIT_MARGIN_SECONDS = 2.0     # time allowed for COMMIT itself after the last clock read inside the transaction (G1)
CAPITAL = 1_000_000.0                            # Rs 10 lakh (rulebook)
STATUS_FILE = "nightly.json"
PROJECT = Path(__file__).resolve().parents[3]           # the project root (the same as the collector's ROOT)
CONFIG = PROJECT / "config" / "rulebook.json"

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;
CREATE TABLE IF NOT EXISTS rb.paper_era (               -- one paper era per engine version (R10)
    era             INTEGER PRIMARY KEY,
    model_version   VARCHAR NOT NULL,
    first_session   DATE NOT NULL,                       -- the first paper evening; the 6-month clock starts here
    panel_start     DATE NOT NULL,                       -- WARMUP analysis sessions earlier, fixed for the era
    capital         DOUBLE NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL,
    note            VARCHAR
);
CREATE TABLE IF NOT EXISTS rb.paper_review (            -- R9: the written review after a halt, recorded by Arhaan
    session_date    DATE PRIMARY KEY,
    recorded_at     TIMESTAMPTZ NOT NULL,
    note            VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS rb.paper_ledger (            -- the operational paper book after each evening (review P0.2)
    era             INTEGER NOT NULL,
    session_date    DATE NOT NULL,
    row_index       INTEGER NOT NULL,                    -- the evening's row in the era's fixed panel
    state           BLOB NOT NULL,                       -- the engine as it stood after the evening (pickle)
    sha256          VARCHAR NOT NULL CHECK (length(sha256) = 64),
    source          VARCHAR NOT NULL,                    -- 'ledger' (carried forward) or 'replay' (first evening or bootstrap)
    saved_at        TIMESTAMPTZ NOT NULL,
    decision_run_id VARCHAR,                             -- review 3: the rb.run / rb.freeze decision this book follows
    order_sheet_sha256 VARCHAR,                          -- and the frozen order sheet's hash, committed together
    PRIMARY KEY (era, session_date)
);
CREATE TABLE IF NOT EXISTS rb.paper_challenger_ledger (  -- review 3, point 4: the forward-carried challenger books
    era             INTEGER NOT NULL,
    session_date    DATE NOT NULL,
    row_index       INTEGER NOT NULL,
    state           BLOB NOT NULL,                       -- books.Runner.state() plus the forward history record
    sha256          VARCHAR NOT NULL CHECK (length(sha256) = 64),
    history         VARCHAR NOT NULL,                    -- 'forward' or 'recalculated' (research, not evidence)
    forward_from    DATE NOT NULL,                       -- promotion evidence starts here
    decision_run_id VARCHAR NOT NULL,
    saved_at        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (era, session_date)
);
CREATE TABLE IF NOT EXISTS rb.freeze_commit (           -- G1: operational precaution only, never evidence
    run_id          VARCHAR PRIMARY KEY,                 -- the order sheet's rb.run / rb.freeze decision
    session_date    DATE NOT NULL,
    decided_at      TIMESTAMPTZ NOT NULL,                -- the decision body was complete (= rb.freeze.frozen_at)
    checked_at      TIMESTAMPTZ NOT NULL,                -- last clock read inside the transaction, after every write
    durable_by      TIMESTAMPTZ NOT NULL,                -- checked_at + the commit margin: must be before 23:59 IST
    margin_seconds  DOUBLE NOT NULL
);
CREATE TABLE IF NOT EXISTS rb.freeze_confirm (          -- B.2: the only authorisation of a frozen decision
    run_id          VARCHAR PRIMARY KEY,                 -- rb.freeze run (order sheet or challenger report)
    session_date    DATE NOT NULL,
    artifact        VARCHAR NOT NULL,
    sha256          VARCHAR NOT NULL CHECK (length(sha256) = 64),  -- must equal rb.freeze.sha256 of that run
    confirmed_at    TIMESTAMPTZ NOT NULL,                -- clock read after durability was observed: must be before
                                                         -- 23:59 IST of session_date
    basis           VARCHAR NOT NULL,                    -- 'commit_returned' or 'read_back_on_rerun'
    recorded_at     TIMESTAMPTZ NOT NULL                 -- when this record was written (may be later)
);
CREATE TABLE IF NOT EXISTS rb.freeze_withdrawn (        -- G1: a decision whose COMMIT overran the deadline
    run_id          VARCHAR PRIMARY KEY,
    session_date    DATE NOT NULL,
    decided_at      TIMESTAMPTZ NOT NULL,
    durable_by      TIMESTAMPTZ NOT NULL,
    confirmed_at    TIMESTAMPTZ NOT NULL,                -- clock read after COMMIT returned: at or after 23:59 IST
    withdrawn_at    TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS rb.nightly_log (             -- every nightly attempt, success or not
    session_date    DATE,
    started_at      TIMESTAMPTZ NOT NULL,
    seconds         DOUBLE NOT NULL,
    status          VARCHAR NOT NULL,
    message         VARCHAR,
    stages_json     VARCHAR NOT NULL,
    era             INTEGER
);
"""


def apply(con):
    con.execute(DDL)
    for col in ("decision_run_id", "order_sheet_sha256"):        # a ledger table from before review 3
        con.execute(f"ALTER TABLE rb.paper_ledger ADD COLUMN IF NOT EXISTS {col} VARCHAR")


class NotEnoughHistory(RuntimeError):
    pass


def settings() -> dict:
    """config/rulebook.json "nightly", over these defaults (paths relative to the project root). `actions`: the
    audited corporate-action register (intelligence.corporate_actions, or the archived C05 action_evidence.json),
    applied to every evening's returns, factors and gap input; a configured file that is missing or invalid fails
    the night rather than running without it."""
    out = {"enabled": True, "research_db": "data/research/rulebook.duckdb", "inbox": "data/nse/inbox/rulebook",
           "capital": CAPITAL, "refresh_research_db": True, "challengers": True, "actions": None}
    if CONFIG.exists():
        out.update(json.loads(CONFIG.read_text(encoding="utf-8")).get("nightly", {}))
    return out


# ------------------------------------------------------------------------------------------- the era
@dataclass(frozen=True)
class Era:
    era: int
    model_version: str
    first_session: dt.date
    panel_start: dt.date
    capital: float


def current_era(con, version: str) -> Era | None:
    apply(con)
    row = con.execute("SELECT era, model_version, first_session, panel_start, capital FROM rb.paper_era "
                      "WHERE model_version = ? ORDER BY era DESC LIMIT 1", [version]).fetchone()
    return None if row is None else Era(*row)


def start_era(con, version: str, analysis: list, session: dt.date, capital: float, now) -> Era:
    """Start the paper era of `version` at `session` (WARMUP analysis sessions of history are required)."""
    apply(con)
    k = analysis.index(session)
    if k < WARMUP:
        raise NotEnoughHistory(f"the paper log needs {WARMUP} analysis sessions before its first evening; the "
                               f"research database holds {k} before {session}. Run the backfill first.")
    previous = con.execute("SELECT max(era) FROM rb.paper_era").fetchone()[0]
    era = Era(1 if previous is None else previous + 1, version, session, analysis[k - WARMUP], float(capital))
    note = "first paper era" if previous is None else f"engine version changed; era {previous} ends (R10)"
    con.execute("INSERT INTO rb.paper_era VALUES (?,?,?,?,?,?,?)",
                [era.era, era.model_version, era.first_session, era.panel_start, era.capital, now, note])
    return era


def reviews(con) -> list:
    apply(con)
    return [r[0] for r in con.execute("SELECT session_date FROM rb.paper_review ORDER BY 1").fetchall()]


def record_review(con, session: dt.date, note: str, now=None):
    """Arhaan's written R9 review, dated by the session it was written on (lifts a halt from that evening)."""
    if not note or not note.strip():
        raise ValueError("A review needs its text (what went wrong and what was checked).")
    apply(con)
    con.execute("INSERT INTO rb.paper_review VALUES (?,?,?)",
                [session, now or dt.datetime.now(hashing.IST), note.strip()])


# ------------------------------------------------------------------------------------------- columns
def tracked_columns(panel, ref: kernels.Reference):
    """The panel and reference with only the columns tracked on at least one row. Untracked columns are left
    out of every kernel, so the evenings are the same; they only cost time (checked by a test)."""
    keep = np.flatnonzero((np.asarray(ref.tracked) == 1).any(axis=0))
    if len(keep) == panel.N:
        return panel, ref
    k = keep
    p = dataclasses.replace(
        panel, ids=tuple(panel.ids[j] for j in k), raw={f: v[:, k] for f, v in panel.raw.items()},
        series=panel.series[:, k], symbol=panel.symbol[:, k], ret=panel.ret[:, k],
        ret_reason=panel.ret_reason[:, k], factor=panel.factor[:, k],
        events=tuple(e for e in panel.events if e[0] in set(panel.ids[j] for j in k)))
    return p, kernels.Reference(np.asarray(ref.tracked)[:, k], ref.classification, ref.provenance)


# ------------------------------------------------------------------------------------------- sources
@dataclass
class Sources:
    """Where an evening's inputs come from: the research database (`db_sources`), or synthetic in tests.

    analysis(as_of) -> analysis sessions up to as_of; panel(as_of, start) -> pit.Panel from start to as_of;
    reference(panel) -> kernels.Reference; restrict(panel, received_by=) -> restrict callable; extras(inp) ->
    books.Extras; bands(panel) -> [T, N] price bands at each open, or None (review 3, point 7)."""
    analysis: object
    panel: object
    reference: object
    restrict: object
    extras: object
    bands: object = None


def db_sources(con) -> Sources:
    from . import calendar as cal_mod, pit, universe as U
    from .challengers import books
    from .lenses import delivery as DL, oi as OI

    def analysis(as_of):
        return list(cal_mod.load(con, as_of).analysis)

    def panel(as_of, start):
        a = analysis(as_of)
        return pit.load(con, as_of, a.index(as_of) - a.index(start) + 1)

    def extras(inp):
        p = inp.panel
        fut = OI.load(con, p)
        dl = DL.measure(p, deal_day=DL.deal_days(con, p), short_sold=DL.short_sold(con, p))
        return books.prepare_extras(inp, oi=(fut, OI.measure(p, fut)), delivery=dl)

    # live rule: an unknown band, surveillance list or results date blocks a buy (events.py)
    # review 3, point 6: each evening sees the rows as received by its own deadline, and none received after the run
    # started; point 7: the price bands at each open go to the replay's fills
    from . import events as EV
    return Sources(analysis, panel, kernels.assumed_reference,
                   lambda p, received_by=None: U.restrict_from_db(con, p.sessions, unknown="block",
                                                                  received_by=received_by),
                   extras, lambda p: EV.band_panel(con, p))


# ------------------------------------------------------------------------------------------- labels
def _num(x, nd=6):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


def labels(inp, x, t: int, ids) -> dict:
    """The rulebook's logged labels for each id on the evening of row t: H60 maturity, sector, quadrant and
    breadth, and the positioning features (unknown is null, never zero)."""
    from .lenses import leadership_h60 as H60, sectors as SC
    p = inp.panel
    col = {i: j for j, i in enumerate(p.ids)}
    mat = H60.maturity(inp.lead, H60.measure(inp.run))
    sec = SC.measure(inp.run)
    out = {}
    for i in ids:
        j = col.get(i)
        if j is None:
            continue
        name, quad, breadth = sec.for_stock(t, j)
        row = {"h60": mat[t, j], "sector": name, "quadrant": quad, "breadth": _num(breadth, 4)}
        if x is not None:
            row.update(delivery_only=_num(x.delivery_only[t, j], 4), oi_only=_num(x.oi_only[t, j], 4),
                       cr=_num(x.cr[t, j], 4), ed20=_num(x.ed20[t, j], 6), sm=_num(x.sm[t, j], 4),
                       n20=_num(x.n20[t, j], 0))
            dl = getattr(x, "delivery", None)
            if dl is not None and getattr(dl, "signed_sum", None) is not None:
                row.update(ed20_signed=_num(dl.ed20_signed[t, j], 6),
                           delivery_signed=_num(dl.ed20_signed_fallback[t, j], 4),
                           excess_pct=_num(dl.ed20_fallback_pct[t, j], 2),
                           persistence=_num(dl.persistence[t, j], 0),
                           concentration=_num(dl.concentration[t, j], 4))
            if getattr(x, "cr_before", None) is not None:
                row.update(cr_before=_num(x.cr_before[t, j], 4))
            ab = getattr(x, "absorption", None)
            if ab is not None:
                row.update(a20=_num(ab.a20[t, j], 0), d20=_num(ab.d20[t, j], 4), ab20=_num(ab.ab20[t, j], 0))
        out[i] = row
    return out


def book_risk(inp, res, sheet, snap, t: int) -> dict:
    """Fix 7: the book after tonight's orders (held less sells, plus buys at the evening close), its volatility
    from the stocks' actual co-movement beside R6's assumed-correlation figure; logged, never a cap. The R5
    stressed loss is an estimate from past overnight gaps, not the most a position can lose (fix 7 wording)."""
    from .live import exposure as X
    p = inp.panel
    col = {i: j for j, i in enumerate(p.ids)}
    shares = {i: ps.shares for i, ps in res.engine.positions.items()}
    for o in sheet.orders:
        shares[o.security_id] = shares.get(o.security_id, 0) + (o.shares if o.side == "buy" else -o.shares)
    book = sorted(i for i, n in shares.items() if n > 0 and i in col)
    values = [shares[i] * snap.close.get(i, float("nan")) for i in book]
    with np.errstate(invalid="ignore", divide="ignore"):
        lr = np.log1p(np.asarray(p.ret, float))
    js = [col[i] for i in book]
    window = lr[t - X.VOL_WINDOW + 1:t + 1][:, js] if t + 1 >= X.VOL_WINDOW else np.empty((0, len(js)))
    out = X.covariance_risk(values, sheet.equity, window, X.sessions_per_year(p.sessions, t),
                            vols=[snap.vol.get(i, float("nan")) for i in book])
    # Review 2, P1.3: R6 sizes the crash cap with the H40 fit's beta (rulebook, floored at 0.8). The beta on the
    # index's down days of the last 250 sessions is logged beside it so a crash-time jump in beta can be seen.
    betas = [snap.beta.get(i, float("nan")) for i in book]
    raw = (float(np.dot(values, betas) / np.sum(values)) if book and np.isfinite(betas).all()
           and np.sum(values) > 0 else None)
    index = p.index_close.get(inp.index_name)
    sb, days = (np.full(len(js), np.nan), 0)
    if index is not None and t >= 1:
        c = np.asarray(index, float)
        lo = max(1, t - X.STRESS_DAY_WINDOW + 1)
        mret = c[lo:t + 1] / c[lo - 1:t] - 1
        sb, days = X.stress_day_beta(np.asarray(p.ret, float)[lo:t + 1][:, js], mret)
    known = np.isfinite(sb)
    out["beta"] = {
        "book_h40": X.book_beta(values, betas), "book_h40_unfloored": raw,
        "book_stress_days": (float(np.dot(np.asarray(values)[known], sb[known]) / np.sum(np.asarray(values)[known]))
                             if known.any() and np.sum(np.asarray(values)[known]) > 0 else None),
        "stress_days": days, "stocks_with_stress_beta": int(known.sum()), "stocks": len(book),
        "note": ("R6 uses the H40 beta (floored at 0.8). The stress-day beta is the slope on the index's days "
                 "down more than 1% over the last 250 sessions, value-weighted over the stocks with 20 or more "
                 "such days; it is logged, never a cap. A stress-day beta well above the H40 beta means the "
                 "crash cap is too generous for this book."),
    }
    out["stressed_loss_note"] = ("R5's stressed loss is an estimate from past overnight gaps, not the most a "
                                 "position can lose: locked limits, suspensions and corporate events can lose more")
    from .live import sizing as SZ
    out["gap_threshold"] = {"min_observations": SZ.MIN_GAP_OBSERVATIONS, "window": SZ.GAP_WINDOW,
                            "status": SZ.GAP_THRESHOLD_STATUS}
    return out


WATCH = {"l_only": "L+R-", "l_positive_r_unknown": "L+R?"}


def watch_list(inp, t: int) -> list:
    """Leaders never bought (rulebook R3): leaders without resilience and leaders whose resilience cannot be
    measured yet, covered stocks only, by H20 percentile."""
    p = inp.panel
    rows = []
    for j in range(p.N):
        state = WATCH.get(inp.lanes.category[t, j])
        if state is None or not inp.uni.covered[t, j]:
            continue
        rows.append(dict(security_id=p.ids[j], symbol=p.symbol[t, j], state=state,
                         h20_percentile=_num(inp.lead.percentile[t, j], 2),
                         h40_score=_num(inp.res.score[t, j], 6)))
    rows.sort(key=lambda r: (-(r["h20_percentile"] or -1), r["security_id"]))
    return rows


def book_state(res, snap, sessions) -> dict:
    """Cash and holdings after tonight's evening. `sessions`: the panel's sessions (a holding's buy row indexes them)."""
    eng = res.engine
    pos = []
    for i, ps in sorted(eng.positions.items()):
        close = snap.close.get(i, float("nan"))
        pos.append(dict(security_id=i, symbol=ps.symbol, sleeve=ps.sleeve, shares=ps.shares,
                        buy_price=_num(ps.buy_price, 4), bought=sessions[ps.buy_row]
                        if 0 <= ps.buy_row < len(sessions) else None,
                        lane=ps.lane, fresh=ps.fresh, close=_num(close, 4),
                        value=_num(ps.shares * close, 2), gain=_num(close / ps.buy_price - 1, 6)))
    return {"cash": _num(eng.cash, 2), "positions": pos}


def decisions(sheet) -> dict:
    """The part of an evening the restatement check compares: equity and the orders."""
    return {"equity": round(sheet.equity, 2),
            "orders": sorted((o.side, o.security_id, int(o.shares)) for o in sheet.orders)}


def frozen_decisions(con, version, first, last) -> dict:
    out = {}
    ok = authorised_runs(con, version, first, last)
    for day, text, run_id in con.execute(
            "SELECT session_date, payload_json, run_id FROM rb.freeze WHERE artifact = 'order_sheet' "
            "AND model_version = ? AND session_date BETWEEN ? AND ?", [version, first, last]).fetchall():
        if ok.get(day, (None,))[0] != run_id:        # B.2: an unconfirmed freeze is not a decision
            continue
        body = json.loads(text)
        out[day] = {"equity": round(float(body["decision"]["equity"]), 2),
                    "orders": sorted((o["side"], o["security_id"], int(o["shares"])) for o in body["orders"])}
    return out


# ------------------------------------------------------------------------------------------- the paper ledger
def _blob(state) -> tuple[bytes, str]:
    import hashlib
    import pickle
    blob = pickle.dumps(state, protocol=4)
    return blob, hashlib.sha256(blob).hexdigest()


def _unblob(day, blob: bytes, digest: str, what="paper ledger"):
    import hashlib
    import pickle
    if hashlib.sha256(blob).hexdigest() != digest:
        raise RuntimeError(f"the {what} for {day} does not match its hash")
    try:
        return pickle.loads(blob)
    except Exception as exc:  # noqa: BLE001 - say what failed; never fall back silently
        raise RuntimeError(f"the {what} for {day} cannot be read by this code: {type(exc).__name__}") from exc


def save_ledger(con, era: Era, session: dt.date, state: dict, source: str, at, decision_run_id: str,
                order_sheet_sha256: str) -> bool:
    """Store the book after the evening of `session`, once, bound to the frozen decision it follows (review 3,
    point 2). Called only inside the freeze transaction and only for a frozen evening. Returns True when written."""
    if con.execute("SELECT 1 FROM rb.paper_ledger WHERE era = ? AND session_date = ?",
                   [era.era, session]).fetchone():
        return False
    blob, digest = _blob(state)
    con.execute("INSERT INTO rb.paper_ledger (era, session_date, row_index, state, sha256, source, saved_at, "
                "decision_run_id, order_sheet_sha256) VALUES (?,?,?,?,?,?,?,?,?)",
                [era.era, session, int(state["row"]), blob, digest, source, at, decision_run_id, order_sheet_sha256])
    return True


def load_ledger(con, era: Era, before: dt.date):
    """(session, state, source) of the newest stored book before `before`, or None. A record that does not match its
    hash, cannot be read, or is not bound to the frozen order sheet of its evening raises: the night fails visibly
    rather than rebuilding the book from a replay."""
    # B.2, fail closed: only a book that follows an authorised (confirmed in time) order sheet may be resumed; a
    # book bound to an unconfirmed decision stays in the table as a record and is never carried forward
    rows = con.execute("SELECT l.session_date, l.state, l.sha256, l.source, l.decision_run_id, l.order_sheet_sha256, "
                       "c.confirmed_at FROM rb.paper_ledger l JOIN rb.freeze_confirm c "
                       "ON c.run_id = l.decision_run_id AND c.artifact = 'order_sheet' "
                       "JOIN rb.freeze f ON f.run_id = c.run_id AND f.sha256 = c.sha256 "  # the ledger's own hash
                       "WHERE l.era = ? AND l.session_date < ? "                          # binding is checked
                       "ORDER BY l.session_date DESC", [era.era, before]).fetchall()     # below, loudly
    row = next((r for r in rows if _in_time(r[0], r[6])), None)
    if row is None:
        return None
    state = _unblob(row[0], bytes(row[1]), row[2])
    if row[5] is not None:
        frozen = con.execute("SELECT run_id, sha256 FROM rb.freeze WHERE session_date = ? AND artifact = 'order_sheet' "
                             "AND run_id = ?", [row[0], row[4]]).fetchone()
        if frozen is None or frozen[1] != row[5]:
            raise RuntimeError(f"the paper ledger for {row[0]} is not bound to a frozen order sheet with its hash")
    return row[0], state, row[3]


def save_challengers(con, era: Era, session: dt.date, state: dict, history: str, forward_from: dt.date,
                     decision_run_id: str, at) -> bool:
    if con.execute("SELECT 1 FROM rb.paper_challenger_ledger WHERE era = ? AND session_date = ?",
                   [era.era, session]).fetchone():
        return False
    blob, digest = _blob(state)
    con.execute("INSERT INTO rb.paper_challenger_ledger VALUES (?,?,?,?,?,?,?,?,?)",
                [era.era, session, int(state["row"]), blob, digest, history, forward_from, decision_run_id, at])
    return True


def load_challengers(con, era: Era, before: dt.date):
    """(session, state, history, forward_from) of the newest forward challenger books before `before`, or None."""
    rows = con.execute("SELECT p.session_date, p.state, p.sha256, p.history, p.forward_from, c.confirmed_at "
                       "FROM rb.paper_challenger_ledger p JOIN rb.freeze_confirm c ON c.run_id = p.decision_run_id "
                       "AND c.artifact = 'order_sheet' JOIN rb.freeze f ON f.run_id = c.run_id AND f.sha256 = c.sha256 "
                       "WHERE p.era = ? AND p.session_date < ? ORDER BY p.session_date DESC",
                       [era.era, before]).fetchall()
    row = next((r for r in rows if _in_time(r[0], r[5])), None)   # B.2: authorised decisions only
    if row is None:
        return None
    return row[0], _unblob(row[0], bytes(row[1]), row[2], "challenger ledger"), row[3], row[4]


def _in_time(session: dt.date, confirmed_at) -> bool:
    return confirmed_at is not None and hashing.may_freeze(session, _aware(confirmed_at))


def authorised_runs(con, version: str, first: dt.date, last: dt.date, artifact: str = "order_sheet") -> dict:
    """{session: (run_id, sha256)} of the frozen decisions that are authorised (B.2, fail closed).

    A freeze is authorised only when rb.freeze_confirm holds a record for its exact run id and hash whose
    confirmed_at, an observed clock read taken after the decision was seen to be durable, is before 23:59 IST of
    its session. Anything else (no record, a different hash, a late observation, a withdrawn or failed run) is not
    authorised: its orders are never executed, it is never published as frozen, its paper book and challenger
    books are never resumed and it is never compared as a past decision."""
    rows = con.execute(
        "SELECT f.session_date, f.run_id, f.sha256, c.confirmed_at FROM rb.freeze f "
        "JOIN rb.freeze_confirm c ON c.run_id = f.run_id AND c.sha256 = f.sha256 AND c.artifact = f.artifact "
        "JOIN rb.run r ON r.run_id = f.run_id "
        "WHERE f.artifact = ? AND f.model_version = ? AND f.session_date BETWEEN ? AND ? "
        "AND r.status <> 'failed' AND f.run_id NOT IN (SELECT run_id FROM rb.freeze_withdrawn)",
        [artifact, version, first, last]).fetchall()
    return {d: (run_id, sha) for d, run_id, sha, at in rows if _in_time(d, at)}


def frozen_sessions(con, version: str, first: dt.date, last: dt.date) -> set:
    """Sessions whose order sheet is authorised under this engine version: the only evenings whose orders may ever
    be executed (review 3, points 1 and 3; B.2)."""
    return set(authorised_runs(con, version, first, last))


def _aware(at):
    """DuckDB returns TIMESTAMPTZ in the session time zone; make sure the value carries one."""
    return at if at.tzinfo is not None else at.replace(tzinfo=dt.timezone.utc)


def ledger_sessions(con, era: Era) -> set:
    return {d for (d,) in con.execute("SELECT session_date FROM rb.paper_ledger WHERE era = ?", [era.era]).fetchall()}


def freeze_record(con, session: dt.date, artifact: str, version: str) -> dict | None:
    """The committed freeze of one artifact, as the published file carries it; rebuilt from the database alone."""
    row = con.execute("SELECT f.sha256, f.run_id, f.frozen_at, c.durable_by, k.confirmed_at, k.basis FROM rb.freeze f "
                      "LEFT JOIN rb.freeze_commit c ON c.run_id = f.run_id "
                      "LEFT JOIN rb.freeze_confirm k ON k.run_id = f.run_id AND k.sha256 = f.sha256 "
                      "AND k.artifact = f.artifact WHERE f.session_date = ? "
                      "AND f.artifact = ? AND f.model_version = ?", [session, artifact, version]).fetchone()
    if row is None:
        return None
    iso = lambda at: None if at is None else (at.isoformat() if hasattr(at, "isoformat") else str(at))
    ok = session in authorised_runs(con, version, session, session, artifact)
    # B.2: "frozen" (the only status the API and the tab treat as executable) is reserved for an authorised record
    return {"status": "frozen" if ok else NOT_CONFIRMED, "authorised": ok, "sha256": row[0], "run_id": row[1],
            "at": iso(row[2]), "decided_at": iso(row[2]), "durable_by": iso(row[3]),
            "confirmed_at": iso(row[4]), "confirmation": row[5]}


def republish(con, root: Path, session: dt.date, version: str | None = None) -> str:
    """Publish the evening of `session` again from its committed record (rb.freeze), for a crash after the commit
    and before the file was written (review 3, point 2). The same body is a no-op."""
    version = version or order_sheet.engine_version()
    rec = freeze_record(con, session, "order_sheet", version)
    if rec is None:
        raise RuntimeError(f"no frozen order sheet for {session} under {version}")
    if not rec["authorised"]:                    # B.2: never publish an unconfirmed decision as frozen
        raise RuntimeError(f"the order sheet for {session} is frozen but has no confirmation before 23:59 IST; it "
                           f"is not authorised and is not published")
    body = json.loads(con.execute("SELECT payload_json FROM rb.freeze WHERE session_date = ? AND artifact = "
                                  "'order_sheet' AND model_version = ?", [session, version]).fetchone()[0])
    return _publish(root, session, {**body, "freeze": rec}, None)


# ------------------------------------------------------------------------------------------- one evening
class Clock:
    def __init__(self):
        self.stages, self._t = {}, time.perf_counter()

    def lap(self, name):
        now = time.perf_counter()
        self.stages[name] = round(self.stages.get(name, 0.0) + now - self._t, 3)
        self._t = now


def evening(store, sources: Sources, session: dt.date, root: Path, *, now=None, capital=CAPITAL,
            challengers=True, clock: Clock | None = None, wall=None, actions=None) -> dict:
    """Decide, freeze and publish the paper evening of `session`. Returns the status record (raises on error).

    `wall()` is read again at the moment of the freeze, so the 23:59 IST deadline is judged when the decision is
    actually stored, not when the run started (review P0.3). With only `now` given (tests), the clock stands still
    at `now`.

    Review 3:
      * an evening that misses the deadline creates no executable orders, does not move the paper ledger and is
        reported as status "late", never "ok" (point 1);
      * the frozen order sheet, the paper book that follows it, the challenger report and the forward challenger
        books are committed in one database transaction, bound by the decision's run id and the order sheet's
        hash; the published file is built from that committed record (point 2);
      * only evenings with a frozen order sheet ever have their orders executed, in the paper book and in every
        challenger book; any other evening's orders are discarded (point 3);
      * the challenger books are carried forward from rb.paper_challenger_ledger; promotion evidence starts where
        that forward history starts (point 4);
      * inputs are taken as they had been received when the run started (point 6).

    `actions`: the corporate-action register, applied once to the panel's returns and factors (pit.apply_actions)
    and to the gap input; the payload records its fingerprint, source file and counts. The register is
    retrospective (admission times unverified), so a register changed later restates earlier evenings in the
    research re-walk (logged as restated) and never moves the stored paper book."""
    from . import schema
    clock = clock or Clock()
    wall = wall or ((lambda: now) if now is not None else (lambda: dt.datetime.now(hashing.IST)))
    now = wall()
    schema.apply(store)
    apply(store)
    version = order_sheet.engine_version()
    analysis = sources.analysis(session)
    if session not in analysis:
        raise ValueError(f"{session} is not an analysis session in the research database")
    era = current_era(store, version) or start_era(store, version, analysis, session, capital, now)
    if session < era.first_session:
        raise ValueError(f"{session} is before the paper era's first evening {era.first_session}")
    panel = sources.panel(session, era.panel_start)
    if panel.sessions[0] != era.panel_start or panel.sessions[-1] != session:
        raise ValueError(f"the panel runs {panel.sessions[0]} to {panel.sessions[-1]}, not "
                         f"{era.panel_start} to {session}: the research calendar changed")
    applied = None
    if actions is not None:
        from . import pit
        panel, applied = pit.apply_actions(panel, actions)
    panel, ref = tracked_columns(panel, sources.reference(panel))
    clock.lap("load")
    inp = replay.prepare(panel, ref, _restrict(sources, panel, now), bands=_bands(sources, panel), actions=actions)
    clock.lap("kernels")
    start, t = panel.sessions.index(era.first_session), panel.T - 1
    recorded = reviews(store)
    # evenings whose orders may be executed: the frozen ones, and tonight (whose orders are discarded again below
    # if tonight misses the deadline: the ledger is then not saved)
    frozen_days = frozen_sessions(store, version, era.first_session, session)
    authorised = {k for k, d in enumerate(panel.sessions) if d in frozen_days} | {t}
    # research replay: the whole era re-walked on tonight's data, only to find evenings that would now be decided
    # differently (restatements). It never supplies tonight's book.
    check = replay.walk(inp, era.capital, start=start, end=t, reviews=recorded, authorised=authorised)
    clock.lap("walk")
    # operational ledger: the book carried forward from the last stored evening (review P0.2)
    prev = load_ledger(store, era, session)
    notes = []
    if prev is not None:
        kept = ledger_sessions(store, era)
        missing = sorted(d for d in frozen_days if prev[0] < d < session and d not in kept)
        if missing:
            raise RuntimeError(f"the paper ledger has no book for the frozen evening(s) "
                               f"{', '.join(d.isoformat() for d in missing)}: the record is incomplete")
        res = replay.walk(inp, era.capital, end=t, reviews=recorded, state=prev[1], authorised=authorised)
        source = "ledger"
    else:
        res, source = check, "replay"
        if session != era.first_session:
            notes.append(f"the paper ledger starts tonight from the replay of the era (no stored book before "
                         f"{session.isoformat()}); only frozen evenings' orders were executed in it")
    skipped = [panel.sessions[k].isoformat() for k in res.unauthorised]
    sheet, snap = res.sheets[-1], res.last_snapshot
    clock.lap("ledger")

    restated = []
    old = frozen_decisions(store, version, era.first_session, session)
    for d, sh in zip(check.sessions, check.sheets):
        if d in old and old[d] != decisions(sh):
            restated.append(d.isoformat())
    replay_differs = decisions(check.sheets[-1]) != decisions(sheet)

    try:
        x = sources.extras(inp)
    except Exception as exc:  # noqa: BLE001 - labels are logged, never decisive: say so and carry on
        x = None
        notes.append(f"positioning labels unknown tonight: {type(exc).__name__}: {str(exc)[:160]}")
    clock.lap("lenses")
    ids = [c.security_id for c in snap.ranked]
    body = order_sheet.payload(sheet, snap, labels=labels(inp, x, t, ids), watch=watch_list(inp, t),
                               tide_state={"state": str(inp.tide["state"][t]), "reason": inp.tide["reason"][t]})
    body["checklist"] = order_sheet.checklist(sheet, snap)
    body["book"] = book_state(res, snap, panel.sessions)
    body["risk"] = book_risk(inp, res, sheet, snap, t)
    body["paper"] = {"era": era.era, "first_session": era.first_session, "capital": era.capital,
                     "evenings": t - start + 1, "reviews_recorded": len(recorded),
                     "restated": restated, "book_source": source, "replay_differs_tonight": replay_differs,
                     "evenings_not_frozen": skipped,
                     "deferred": intraday_oi.status(store, session)}
    body["inputs"] = inputs_evidence(inp, panel)
    body["corporate_actions"] = applied if applied is not None else \
        "none: no register configured, so share resets the source left unrebased read as raw returns and gaps"
    body["notes"] = list(body["notes"]) + notes + list(x.notes if x is not None else [])
    body = json.loads(hashing.canonical_json(_finite(body)))   # plain JSON types (NaN -> null), as frozen

    report, cstate = None, None
    already = store.execute("SELECT 1 FROM rb.paper_challenger_ledger WHERE era = ? AND session_date = ?",
                            [era.era, session]).fetchone() is not None
    if challengers and x is not None and not already:
        report, cstate = paper_books(store, inp, x, era, start, t, authorised)
    clock.lap("challengers")

    frozen, executable = _commit(store, era, session, body, res, source, report, cstate, wall, version)
    clock.lap("freeze")
    if report is not None and executable:
        report["freeze"] = freeze_record(store, session, "challengers", version)
        _write_json(root / "paper" / f"paper_{session.isoformat()}.json", report)
    if executable:
        published = republish(store, root, session, version)
    else:                                       # late: shown, marked not frozen and not executable, never kept
        published = _publish(root, session, {**body, "freeze": frozen, "executable": False}, wall())
    clock.lap("publish")
    available_at = wall()                       # G1: when the evening became available to act on
    status = "ok" if executable else "late"
    return {"session": session.isoformat(), "status": status, "era": era.era,
            "first_session": era.first_session.isoformat(), "evenings": t - start + 1, "book_source": source,
            "replay_differs_tonight": replay_differs, "evenings_not_frozen": skipped,
            "orders": len(sheet.orders) if executable else 0, "restated": restated, "freeze": frozen,
            "published": published, "available_at": available_at.isoformat(),
            "corporate_actions": None if applied is None else applied["register"],
            "challengers": "written" if report is not None and executable else
            ("kept earlier" if already else None),
            "notes": notes + ([] if executable else ["tonight's order sheet missed the 23:59 IST deadline: it is "
                                                      "not frozen, its orders will never be executed and the "
                                                      "paper book did not move"]),
            **({} if executable else {"message": frozen["status"]})}


def _restrict(sources, panel, received_by):
    """Restrictions as received by `received_by` where the source can say (review 3, point 6)."""
    try:
        return sources.restrict(panel, received_by=received_by)
    except TypeError:                          # a source without receipt times (older test fakes)
        return sources.restrict(panel)


def _bands(sources, panel):
    f = getattr(sources, "bands", None)
    return None if f is None else f(panel)


def _commit(store, era, session, body, res, source, report, cstate, wall, version):
    """Freeze tonight's decision and authorise it, fail closed (review 3, point 2; G1; B.2). Returns (freeze record,
    executable).

    Stage 1, one transaction: the order sheet's freeze, the paper book bound to it, the challenger report's freeze
    and the forward challenger books. Nothing is kept unless all of it is.

    Stage 2, authorisation: after COMMIT has returned the clock is read (confirmed_at). The decision was durable no
    later than that observed moment. If confirmed_at is before 23:59 IST, a confirmation bound to each new run's id
    and hash is written to rb.freeze_confirm; otherwise the decision is withdrawn (rb.freeze_withdrawn).

    The deadline contract. The event that must precede 23:59 IST of the session is the decision's OBSERVED
    durability: a clock read taken after COMMIT returned, or after the committed rows were read back by a rerun.
    The confirmation record is a durable copy of that observation; it may itself land after the deadline, but no
    decision is executable, published as frozen, resumed as a paper book or a challenger book, or compared as a
    past decision until it exists (`authorised_runs`). A crash between COMMIT and the confirmation therefore leaves
    the decision unauthorised. A rerun on the same session before 23:59 IST may authorise it by reading the
    committed rows back (basis 'read_back_on_rerun'); after 23:59 IST nothing can authorise it.

    Kept apart, as recorded times: decided_at (decision body complete; rb.freeze.frozen_at), durable_by (the
    clock read inside the transaction after every write plus COMMIT_MARGIN_SECONDS; rb.freeze_commit: an
    operational precaution that rolls back early when even the estimate is late, never evidence), confirmed_at
    (observed durability; rb.freeze_confirm) and available_at (publication, reported by `evening`)."""
    decided_at = wall()
    held = freeze_record(store, session, "order_sheet", version)
    digest = hashing.sha256_hex(body)
    late = {"status": "not frozen: run after 23:59 IST on the session's day", "sha256": digest,
            "decided_at": decided_at.isoformat()}
    if held is None and not hashing.may_freeze(session, decided_at):
        return late, False
    margin = dt.timedelta(seconds=COMMIT_MARGIN_SECONDS)
    new_runs, durable_by = [], None
    store.execute("BEGIN TRANSACTION")
    try:
        if held is None:
            out = order_sheet.freeze(store, body, session, kind="nightly", at=decided_at, artifact="order_sheet")
            run_id, sha = out["run_id"], out["sha256"]
            new_runs.append((run_id, "order_sheet", sha))
            save_ledger(store, era, session, res.state, source, decided_at, run_id, sha)
        else:
            run_id, sha = held["run_id"], held["sha256"]
            if store.execute("SELECT 1 FROM rb.paper_ledger WHERE era = ? AND session_date = ?",
                             [era.era, session]).fetchone() is None:
                if sha != digest:
                    raise RuntimeError(f"the order sheet for {session} was frozen earlier without its paper book, "
                                       f"and tonight's rerun differs from it: the book cannot be rebuilt honestly")
                save_ledger(store, era, session, res.state, source, decided_at, run_id, sha)
        if report is not None:
            if freeze_record(store, session, "challengers", version) is None:
                out = order_sheet.freeze(store, json.loads(hashing.canonical_json(report)), session,
                                         kind="nightly", at=decided_at, artifact="challengers")
                new_runs.append((out["run_id"], "challengers", out["sha256"]))
            h = report["history"]
            save_challengers(store, era, session, cstate, h["kind"], dt.date.fromisoformat(h["forward_from"]),
                             run_id, decided_at)
        if held is None:
            checked_at = wall()                       # after every write, immediately before COMMIT
            durable_by = checked_at + margin
            if not hashing.may_freeze(session, durable_by):
                store.execute("ROLLBACK")
                return {**late, "status": "not frozen: the decision could not be made durable before 23:59 IST",
                        "durable_by": durable_by.isoformat()}, False
            store.execute("INSERT INTO rb.freeze_commit VALUES (?,?,?,?,?,?)",
                          [run_id, session, decided_at, checked_at, durable_by, COMMIT_MARGIN_SECONDS])
        store.execute("COMMIT")
    except BaseException:
        store.execute("ROLLBACK")
        raise
    if held is None:
        confirmed_at = wall()                         # observed: COMMIT has returned
        if not hashing.may_freeze(session, confirmed_at):
            _withdraw(store, era, session, run_id, [r for r, _, _ in new_runs], decided_at, durable_by,
                      confirmed_at, wall)
            return {**late, "status": "not frozen: COMMIT finished after 23:59 IST; the decision was withdrawn",
                    "durable_by": durable_by.isoformat(), "confirmed_at": confirmed_at.isoformat()}, False
        _confirm(store, session, new_runs, confirmed_at, "commit_returned", wall)
    else:
        pending = _unconfirmed(store, session, version)
        if pending:
            observed = _read_back(store, pending)     # the committed rows, read again now
            seen_at = wall()                          # durability observed no later than this
            if observed and hashing.may_freeze(session, seen_at):
                _confirm(store, session, pending, seen_at, "read_back_on_rerun", wall)
    rec = freeze_record(store, session, "order_sheet", version)
    if not rec["authorised"]:
        return rec, False
    if rec["sha256"] != digest:
        rec = {**rec, "status": "frozen earlier; tonight's rerun differs and was not kept"}
    return rec, True


def _unconfirmed(store, session, version) -> list:
    """(run_id, artifact, sha256) of tonight's frozen runs that have no confirmation."""
    return [tuple(r) for r in store.execute(
        "SELECT f.run_id, f.artifact, f.sha256 FROM rb.freeze f JOIN rb.run r ON r.run_id = f.run_id "
        "WHERE f.session_date = ? AND f.model_version = ? AND f.artifact IN ('order_sheet', 'challengers') "
        "AND r.status <> 'failed' AND f.run_id NOT IN (SELECT run_id FROM rb.freeze_confirm)",
        [session, version]).fetchall()]


def _read_back(store, runs) -> bool:
    """True when every run's committed freeze is visible now with its hash and verifies against its payload."""
    for run_id, artifact, sha in runs:
        row = store.execute("SELECT sha256, payload_json FROM rb.freeze WHERE run_id = ? AND artifact = ?",
                            [run_id, artifact]).fetchone()
        if row is None or row[0] != sha or hashing.sha256_hex(json.loads(row[1])) != sha:
            return False
    return True


def _confirm(store, session, runs, confirmed_at, basis, wall):
    """Write the authorisation of `runs` (B.2): one record per run, bound to its id and hash, in one transaction."""
    store.execute("BEGIN TRANSACTION")
    try:
        recorded = wall()
        for run_id, artifact, sha in runs:
            store.execute("INSERT INTO rb.freeze_confirm VALUES (?,?,?,?,?,?,?)",
                          [run_id, session, artifact, sha, confirmed_at, basis, recorded])
        store.execute("COMMIT")
    except BaseException:
        store.execute("ROLLBACK")
        raise


def _withdraw(store, era, session, run_id, runs, decided_at, durable_by, confirmed_at, wall):
    """Remove a decision whose COMMIT overran the deadline (G1), in one transaction, keeping a record that it
    happened (rb.freeze_withdrawn) and its runs marked failed."""
    store.execute("BEGIN TRANSACTION")
    try:
        for r in runs:
            store.execute("DELETE FROM rb.freeze WHERE run_id = ?", [r])
        store.execute("DELETE FROM rb.paper_ledger WHERE era = ? AND session_date = ? AND decision_run_id = ?",
                      [era.era, session, run_id])
        store.execute("DELETE FROM rb.paper_challenger_ledger WHERE era = ? AND session_date = ? "
                      "AND decision_run_id = ?", [era.era, session, run_id])
        store.execute("DELETE FROM rb.freeze_commit WHERE run_id = ?", [run_id])
        for r in runs:                       # the run stays as the audit trail, marked failed (and DuckDB cannot
            store.execute("UPDATE rb.run SET status = 'failed', note = ? WHERE run_id = ?",   # delete a referenced
                          ["withdrawn: COMMIT finished after 23:59 IST", r])                  # row in one go)
        store.execute("INSERT INTO rb.freeze_withdrawn VALUES (?,?,?,?,?,?)",
                      [run_id, session, decided_at, durable_by, confirmed_at, wall()])
        store.execute("COMMIT")
    except BaseException:
        store.execute("ROLLBACK")
        raise


def inputs_evidence(inp, panel) -> dict:
    """How tonight's restriction inputs were known (review 3, point 6; G2), counted from the exact rows the rule used
    tonight and over the panel, as selected by receipt time. Never from the stored tables."""
    from . import receipts
    used = getattr(inp.restrict, "evidence", None)
    if not isinstance(used, dict):
        return {"unknown": "the restriction source keeps no record of the rows it used"}
    return {"tonight": receipts.summarise(used, [panel.sessions[-1]]), "panel": receipts.summarise(used),
            "note": receipts.NOTE}


def paper_books(store, inp, x, era: Era, start: int, t: int, authorised=None):
    """The challenger and control books over the paper era, carried forward from the stored books (review 3,
    point 4), with the promotion report judged only on the forward history. Returns (report, state to store)."""
    from .challengers import books, promotion as PR
    sessions = list(inp.panel.sessions[start:t + 1])
    session = sessions[-1]
    prev = load_challengers(store, era, session)
    recalculated = []
    if prev is None:
        runner = books.Runner(inp, x, era.capital, start=start, end=t, authorised=authorised)
        forward_from = era.first_session
        if session != era.first_session:          # no stored books: everything before tonight is a re-walk
            recalculated = [d.isoformat() for d in sessions[:-1]]
            forward_from = session
    else:
        _, st, _, forward_from = prev
        recalculated = list(st["recalculated"])
        runner = books.Runner(inp, x, era.capital, start=start, end=t, state=st["runner"], authorised=authorised)
        gap = [inp.panel.sessions[k] for k in range(runner.first, t) if authorised is None or k in authorised]
        if gap:                                   # frozen evenings with no stored books: walked again tonight
            recalculated += [d.isoformat() for d in gap]
            forward_from = session
    report = runner.run()
    k0 = sessions.index(forward_from)
    curves = {k: np.asarray(v)[k0:] for k, v in runner.curves().items()}
    exposure = {k: np.asarray(v)[k0:] for k, v in runner.exposures().items()}
    started = {k: (None if v is None else max(v, forward_from)) for k, v in runner.started().items()}
    report["promotion"] = PR.to_json(PR.report(curves, sessions[k0:], started, exposure=exposure))
    report["kind"] = "paper"
    report["history"] = {"kind": "forward" if forward_from == era.first_session else "partly recalculated",
                         "forward_from": forward_from.isoformat(), "recalculated_sessions": recalculated,
                         "promotion_evidence_from": forward_from.isoformat()}
    report["era"] = {"era": era.era, "first_session": era.first_session, "capital": era.capital}
    report["notes"].append("the challenger books assume the R9 review 10 sessions after a halt; "
                           "the live paper book uses the reviews actually recorded")
    report["notes"].append("every book executes only the orders of evenings whose order sheet was frozen")
    report["notes"].append("C3 (benchmark) and C4 (hedge) are recomputed from tonight's index and price data")
    if recalculated:
        report["notes"].append(f"{len(recalculated)} evening(s) were walked again on later data, not carried "
                               f"forward; promotion evidence starts {forward_from.isoformat()}")
    state = {"runner": runner.state(), "recalculated": recalculated, "row": t}
    return json.loads(hashing.canonical_json(_finite(report))), state


def _finite(x):
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_finite(v) for v in x]
    if isinstance(x, np.generic):
        return _finite(x.item())
    return x


def _freeze(store, body, session, now, artifact) -> dict:
    """Freeze once. The same payload again is a no-op; a different one keeps the first (it is the record)."""
    digest = hashing.sha256_hex(body)
    version = order_sheet.engine_version()
    row = store.execute("SELECT sha256, run_id, frozen_at FROM rb.freeze WHERE session_date = ? AND artifact = ? "
                        "AND model_version = ?", [session, artifact, version]).fetchone()
    if row is not None:
        status = "frozen" if row[0] == digest else "frozen earlier; tonight's rerun differs and was not kept"
        return {"status": status, "sha256": row[0], "run_id": row[1], "at": str(row[2])}
    if not hashing.may_freeze(session, now):
        return {"status": "not frozen: run after 23:59 IST on the session's day", "sha256": digest}
    out = order_sheet.freeze(store, body, session, kind="nightly", at=now, artifact=artifact)
    return {"status": "frozen", "sha256": out["sha256"], "run_id": out["run_id"], "at": now.isoformat()}


def _publish(root, session, body, now) -> str:
    try:
        return str(api.publish(root, session, body, at=now))
    except api.AlreadyPublished:
        return "already published with a different body; the first stands"


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------- the run
def refresh(store, cfg: dict, root: Path, hold: dt.date | None, today: dt.date) -> dict:
    """Load downloaded files not yet in the research database, rebuild when anything new came, import the
    rulebook inbox. Returns counts."""
    from . import backfill, carry_inputs, events
    from market_pulse.intelligence.reference import has_table
    out = {}
    if not has_table(store, "ref", "trading_day"):
        raise RuntimeError("the research database has no calendar yet; run the backfill first")
    last = store.execute("SELECT max(trade_date) FROM ref.trading_day").fetchone()[0]
    if cfg.get("refresh_research_db", True) and last is not None:
        end = (hold - dt.timedelta(days=1)) if hold else today
        loaded = backfill.load_range(store, last - dt.timedelta(days=10), end)
        out["loaded"] = sum(v["loaded"] for v in loaded.values())
        out["failed"] = sum(v["failed"] for v in loaded.values())
        if out["loaded"]:
            backfill.build(store)
    inbox = root / cfg["inbox"]
    if inbox.exists():
        sessions = [r[0] for r in store.execute(
            "SELECT trade_date FROM ref.trading_day WHERE use_in_analysis ORDER BY 1").fetchall()]
        out["events"] = len(events.import_inbox(store, inbox, sessions))
        out["carry"] = len(carry_inputs.import_inbox(store, inbox, sessions))
    return out


def latest_session(store) -> dt.date | None:
    row = store.execute("SELECT max(trade_date) FROM ref.trading_day WHERE use_in_analysis").fetchone()
    return None if row is None else row[0]


def run(store, root: Path, *, app_con=None, cfg=None, hold=None, now=None, sources=None, session=None,
        wall=None) -> dict:
    """One nightly attempt on an open research database. Never raises: the status record says what happened.
    `wall`: the clock read at each freeze (defaults to the real clock, or to `now` when only `now` is given)."""
    cfg = {**settings(), **(cfg or {})}
    wall = wall or ((lambda: now) if now is not None else (lambda: dt.datetime.now(hashing.IST)))
    now = wall()
    clock, began = Clock(), time.perf_counter()
    status = {"at": now.isoformat(), "status": "failed", "session": None}
    try:
        project = Path(cfg.get("project_root", root.parents[1] if root.name == "rulebook" else root))
        status["refresh"] = refresh(store, cfg, project, hold, now.date())
        clock.lap("refresh")
        session = session or latest_session(store)
        if session is None:
            raise RuntimeError("the research database has no sessions yet; run the backfill first")
        status["session"] = session.isoformat()
        actions = None
        if cfg.get("actions"):
            from .gap_study import load_actions
            try:
                actions = load_actions(project / cfg["actions"])
            except Exception as exc:
                raise RuntimeError(f"the configured corporate-action register {cfg['actions']} could not be "
                                   f"loaded: {type(exc).__name__}: {exc}") from exc
        if app_con is not None:
            status["intraday_oi"] = intraday_oi.capture(app_con, store, session)
            clock.lap("intraday_oi")
        status.update(evening(store, sources or db_sources(store), session, root, wall=wall,
                              capital=cfg["capital"], challengers=cfg["challengers"], clock=clock,
                              actions=actions))
    except NotEnoughHistory as exc:
        status.update(status="waiting", message=str(exc))
    except Exception as exc:  # noqa: BLE001 - reported, never allowed to stop the app's nightly
        status.update(status="failed", message=f"{type(exc).__name__}: {str(exc)[:300]}",
                      trace=traceback.format_exc()[-2000:])
    status["seconds"] = round(time.perf_counter() - began, 3)
    status["stages"] = clock.stages
    work = sum(v for k, v in clock.stages.items() if k not in ("refresh", "intraday_oi"))
    status["evening_seconds"] = round(work, 3)
    status["over_budget"] = work > BUDGET_SECONDS
    _record(store, status, now)
    write_status(root, status)
    return status


def _record(store, status, now):
    try:
        apply(store)
        store.execute("INSERT INTO rb.nightly_log VALUES (?,?,?,?,?,?,?)",
                      [status.get("session"), now, status["seconds"], status["status"], status.get("message"),
                       json.dumps(status["stages"]), status.get("era")])
    except Exception:  # noqa: BLE001 - the status file still says what happened
        pass


def write_status(root: Path, status: dict):
    """runtime/rulebook/nightly.json: the last attempt and, kept from earlier files, the last success."""
    path = Path(root) / STATUS_FILE
    previous = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
    last_ok = status if status["status"] == "ok" else previous.get("last_ok")
    slim = {k: v for k, v in status.items() if k != "trace"}
    _write_json(path, {"last_attempt": slim, "last_ok": None if last_ok is None else
                       {k: v for k, v in last_ok.items() if k != "trace"}})
    if status.get("trace"):
        (Path(root) / "nightly_error.log").write_text(status["trace"], encoding="utf-8")


def from_pipeline(db, progress=print, *, hold=None, project: Path | None = None) -> dict | None:
    """Called by the app's nightly after its own steps. Opens the research database only for this run and the
    app database only for the intraday OI summary; any error is reported, never raised."""
    cfg = settings()
    if not cfg.get("enabled", True):
        return None
    project = Path(project or PROJECT)
    root = project / "runtime" / "rulebook"
    db_path = project / cfg["research_db"]
    now = dt.datetime.now(hashing.IST)
    if not db_path.exists():
        status = {"at": now.isoformat(), "status": "waiting", "session": None, "seconds": 0.0, "stages": {},
                  "message": "no research database yet: run the backfill on the PC first "
                             "(python -I -m market_pulse.rulebook.backfill all --start 2020-01-01 --end ...)"}
        write_status(root, status)
        progress("Rulebook paper log: waiting for the research database (run the backfill).")
        return status
    import duckdb
    try:
        store = duckdb.connect(str(db_path))
    except Exception as exc:  # noqa: BLE001
        status = {"at": now.isoformat(), "status": "failed", "session": None, "seconds": 0.0, "stages": {},
                  "message": f"the research database could not be opened (is a research command running?): {exc}"}
        write_status(root, status)
        progress(f"Rulebook paper log: {status['message']}")
        return status
    try:
        app_con = db.cursor() if db is not None else None
        try:
            status = run(store, root, app_con=app_con, cfg={**cfg, "project_root": str(project)}, hold=hold)
        finally:
            if app_con is not None:
                app_con.close()
    finally:
        store.close()
    msg = {"ok": f"evening {status.get('session')} frozen and published", "waiting": status.get("message"),
           "late": f"evening {status.get('session')} missed the 23:59 IST deadline: shown, not frozen, its orders "
                   f"will never be executed",
           "failed": f"failed, yesterday's evening stays up and is marked stale: {status.get('message')}"}
    progress(f"Rulebook paper log: {msg.get(status['status'], status['status'])} ({status['seconds']:.1f} s)")
    if status.get("over_budget"):
        progress(f"Rulebook paper log: the evening took {status['evening_seconds']:.0f} s, over the "
                 f"{BUDGET_SECONDS:.0f} s budget")
    return status


# ------------------------------------------------------------------------------------------- command line
def main(argv=None):
    import argparse

    import duckdb

    ap = argparse.ArgumentParser(description="Rulebook v3.0 nightly paper log (runs inside the app's nightly; "
                                             "use this with the app stopped)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run tonight's evening now (no intraday OI capture: the app holds that DB)")
    r.add_argument("--db", default=None)
    v = sub.add_parser("review", help="record the written R9 review that lifts a halt")
    v.add_argument("--date", type=dt.date.fromisoformat, required=True)
    v.add_argument("--note", required=True)
    v.add_argument("--db", default=None)
    s = sub.add_parser("status", help="print the last nightly attempt")
    u = sub.add_parser("republish", help="write an evening's published file again from its committed record "
                                         "(after a crash between the commit and the file)")
    u.add_argument("--date", type=dt.date.fromisoformat, required=True)
    u.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    cfg = settings()
    root = PROJECT / "runtime" / "rulebook"
    if a.cmd == "status":
        path = root / STATUS_FILE
        print(path.read_text(encoding="utf-8") if path.exists() else "No nightly run yet.")
        return 0
    con = duckdb.connect(str(a.db or PROJECT / cfg["research_db"]))
    try:
        if a.cmd == "republish":
            print(republish(con, root, a.date))
            return 0
        if a.cmd == "review":
            record_review(con, a.date, a.note)
            print(f"Review recorded for {a.date}. The next nightly run lifts the halt from that evening.")
            return 0
        status = run(con, root, cfg={**cfg, "project_root": str(PROJECT)})
        print(json.dumps({k: v for k, v in status.items() if k != "trace"}, indent=2, default=str))
        return 0 if status["status"] in ("ok", "waiting") else 1
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
