"""Build the legacy EOD strategy from the local operating DuckDB."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time

import numpy as np
import pandas as pd

from .. import journal, market_calendar
from . import engine as E
from . import execution as X
from . import signals, weekly
from .common import S, cfg, log

SCORE_COLS = list(E.INGREDIENTS)   # Fuel was removed on 15 Dec 2026 (tracker 19)


def jsonable(x):
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        return None if (x is None or not np.isfinite(x)) else round(float(x), 4)
    if isinstance(x, (dt.date, pd.Timestamp)):
        return str(x)[:10]
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if x is pd.NA or (isinstance(x, float) and np.isnan(x)):
        return None
    return x


def results_calendar(c) -> pd.DataFrame | None:
    p = S.ROOT / c["vetoes"]["results_calendar_file"]
    if not p.exists():
        return None
    df = pd.read_csv(p, dtype=str, comment="#")
    if not len(df):
        return None
    df["symbol"] = df["symbol"].str.strip().str.upper()
    df["result_date"] = pd.to_datetime(df["result_date"], errors="coerce").dt.date
    return df.dropna()


def readings_for(R: dict, side: str, i) -> dict:
    return {ing: {k: (None if pd.isna(s.loc[i]) else round(float(s.loc[i]), 1)) for k, s in parts.items()}
            for ing, parts in R[side].items()}


def run(con) -> int:
    t0 = time.time()
    c = cfg()
    run_id = con.execute("SELECT nextval('strategy.run_id_seq')").fetchall()[0][0]
    started = dt.datetime.now()
    con.execute("BEGIN")
    try:
        sg = signals.build(con)
        f, tide, inst = sg["frame"], sg["tide"], sg["inst"]
        # Keep cash history for warm-up and use daily eligibility for decisions.
        keep = set(f.loc[f.is_fno, "symbol"])
        f = f[f.symbol.isin(keep)].sort_values(["symbol", "trade_date"]).reset_index(drop=True)
        sb = E.steady_inputs(con)
        R = E.readings(f, c, sb)
        f = E.score(f, c, R)
        f = E.phases(f, c)
        # the weekly picture (rolling 5 sessions): a score and one of five categories per stock per day
        wkf = weekly.build(f, c, sb)
        wkf["trade_date"] = pd.to_datetime(wkf["trade_date"])
        f = f.assign(trade_date=pd.to_datetime(f["trade_date"])).merge(
            wkf[["trade_date", "symbol", "weekly_score", "weekly_category"]], on=["trade_date", "symbol"], how="left")
        signals.write(con, "sig.stock_weekly_1d", wkf.rename(columns={
            "weekly_score": "score", "weekly_category": "category", **{f"w_{k}": k for k in
                                                                     ("trend", "vwap", "levels", "run_up", "delivery", "oi")}}))
        as_of = f.trade_date.max()
        log(f"scored {f.symbol.nunique()} F&O stocks, {f.trade_date.nunique()} days, latest {as_of}")

        # sig tables: per-side scores, scorecard (stronger side), setup levels
        side_rows = []
        today_idx = f.index[(f.trade_date == as_of) & f.eligible]
        for side in E.SIDES:
            part = f[["trade_date", "symbol"]].copy()
            part["side"] = side
            for ing in SCORE_COLS:
                part[ing] = f[f"{ing}_{side}"]
            part["conviction"] = f[f"conviction_{side}"]
            part["readings"] = None
            for i in today_idx:  # full reading detail for the latest day only (keeps the table small)
                part.at[i, "readings"] = json.dumps(readings_for(R, side, i))
            part["missing"] = "iv_rank, oi_carried_to_close"
            side_rows.append(part[f.eligible])
        signals.write(con, "sig.stock_side_score_1d", pd.concat(side_rows))
        best_long = f["conviction_long"].fillna(-1) >= f["conviction_short"].fillna(-1)
        sc = f[["trade_date", "symbol", "phase"]].copy()
        for ing in SCORE_COLS:
            sc[f"{ing}_score"] = np.where(best_long, f[f"{ing}_long"], f[f"{ing}_short"])
        sc["direction"] = f["direction"]
        sc["ingredients_agreeing"] = sum((sc[f"{ing}_score"] >= 60).astype(int) for ing in SCORE_COLS)
        sc["calc_version"] = c["version"]
        signals.write(con, "sig.stock_scorecard_1d", sc)
        f["deliv_pct_falling"] = f["deliv_pct_falling"].astype("boolean")
        signals.write(con, "sig.stock_setup_1d", f)

        # playbooks over every day: setups and triggers
        pb = E.playbook_rows(f, c)
        results = results_calendar(c)
        if len(pb):
            pb = E.gate(pb, f, tide, c, results)
        trig = pb[pb.stage == "triggered"] if len(pb) else pb
        hist = trig[trig.veto.isna()] if len(trig) else trig
        outc = E.play_forward(hist, f, c) if len(hist) else pd.DataFrame()
        if len(outc):
            signals.write(con, "strategy.outcome", outc)
        else:
            con.execute("DELETE FROM strategy.outcome")
        odds = E.odds_table(outc, as_of, c)
        con.execute("DELETE FROM strategy.odds")
        historical_odds = pd.concat([E.odds_table(outc, day, c) for day in sorted(f.trade_date.unique())],
                                    ignore_index=True)
        if len(historical_odds):
            con.register("_o", historical_odds)
            con.execute("INSERT INTO strategy.odds (as_of, playbook, side, tide, score_band, cases, wins, timeouts, "
                        "playbook_cases, playbook_rate, p, p_low, p_high, provisional, independent, independent_wins) "
                        "SELECT as_of, playbook, side, tide, score_band, cases, wins, timeouts, playbook_cases, "
                        "playbook_rate, p, p_low, p_high, provisional, independent, independent_wins FROM _o")
            con.unregister("_o")
        log(f"past cases: {len(outc)} ({(outc.result == 'win').sum() if len(outc) else 0} wins, "
            f"{(outc.result == 'open').sum() if len(outc) else 0} still open)")

        # today
        journal = E.read_journal(con)
        open_rev = E.review_open(journal, f, as_of, c)
        today_trig = trig[trig.trade_date == as_of] if len(trig) else trig
        plans = E.decide(today_trig, odds, open_rev, c, outc, as_of) if len(today_trig) else pd.DataFrame()
        today_setups = pb[(pb.trade_date == as_of) & (pb.stage == "setup")] if len(pb) else pb
        triggered_keys = set(zip(today_trig.symbol, today_trig.side)) if len(today_trig) else set()
        if len(today_setups):
            today_setups = today_setups[[(s, d) not in triggered_keys for s, d in zip(today_setups.symbol, today_setups.side)]]

        # strategy.candidate (every candidate, every run) and strategy.trade_plan
        cand = []
        fi = f[f.trade_date == as_of].set_index("symbol")
        for src, stage in ((plans, None), (today_setups, "setup")):
            for _, k in (src.iterrows() if len(src) else []):
                kd = k.to_dict()
                rid = fi.index.get_loc(kd["symbol"]) if kd["symbol"] in fi.index else None
                ridx = f.index[(f.trade_date == as_of) & (f.symbol == kd["symbol"])]
                why = E.why_chain(kd, readings_for(R, kd["side"], ridx[0]) if len(ridx) else None)
                kd["why"] = why
                bucket = ({"act": "act", "frozen": "watch", "watch": "watch"}.get(kd.get("decision"), "none")
                          if stage is None else ("none" if kd.get("veto") else "watch"))
                if stage is not None:
                    kd["state"] = "observed"   # a setup that has not triggered: no plan yet (plan B2)
                cand.append({"run_id": run_id, "as_of": as_of, "symbol": kd["symbol"], "side": kd["side"],
                             "playbook": kd["playbook"],
                             "stage": stage or ("triggered" if kd.get("decision") in ("act", "frozen", "watch") else "rejected"),
                             "bucket": bucket, "phase": kd.get("phase"), "tide": kd.get("tide"),
                             "conviction": kd.get("conviction"), "side_threshold": kd.get("side_threshold"),
                             **{x: kd.get(x) for x in SCORE_COLS}, "trigger_text": kd.get("trigger_text"),
                             "reject_reason": kd.get("reject_reason") or kd.get("veto"), "why": json.dumps(jsonable(why)),
                             "_card": kd})
        cdf = pd.DataFrame(cand)
        if len(cdf):
            cdf = cdf.drop_duplicates(["run_id", "symbol", "side", "playbook"])
            con.register("_c", cdf.drop(columns=["_card"]))
            con.execute("INSERT INTO strategy.candidate SELECT run_id, as_of, symbol, side, playbook, stage, bucket, phase, "
                        "tide, conviction, side_threshold, energy, absorption, sponsorship, CAST(NULL AS DOUBLE), ignition, "
                        "trigger_text, "
                        "reject_reason, why FROM _c")
            con.unregister("_c")
            # plan B2: each candidate's state, futures flags and hypothetical cash size (insert-only, beside
            # strategy.candidate so an earlier release still writes that table unchanged)
            st = pd.DataFrame([{"run_id": run_id, "as_of": as_of, "symbol": x["symbol"], "side": x["side"],
                                "playbook": x["playbook"], "state": x["_card"].get("state") or "observed",
                                "futures_flags": x["_card"].get("futures_flags"), "shares": x["_card"].get("shares"),
                                "notional_rupees": x["_card"].get("notional_rupees"),
                                "risk_rupees": x["_card"].get("risk_rupees"),
                                "not_executed": x["_card"].get("not_executed"),
                                "event_state": x["_card"].get("event_state"),
                                "conviction_coverage": x["_card"].get("conviction_coverage"),
                                "conviction_weights": x["_card"].get("conviction_weights")} for x in cdf.to_dict("records")])
            con.register("_s", st)
            con.execute("INSERT INTO strategy.candidate_state (run_id, as_of, symbol, side, playbook, state, futures_flags, "
                        "shares, notional_rupees, risk_rupees, not_executed, event_state, conviction_coverage, "
                        "conviction_weights) SELECT run_id, as_of, symbol, side, playbook, state, futures_flags, "
                        "CAST(shares AS INTEGER), notional_rupees, risk_rupees, not_executed, event_state, "
                        "CAST(conviction_coverage AS DOUBLE), conviction_weights FROM _s")
            con.unregister("_s")
        if len(plans):
            tp = plans.copy()
            tp["run_id"], tp["as_of"] = run_id, as_of
            tp["why"] = [json.dumps(jsonable(E.why_chain(k, None))) for k in plans.to_dict("records")]
            tp["sector"] = tp["sector"]
            con.register("_p", tp)
            con.execute("""INSERT INTO strategy.trade_plan SELECT run_id, as_of, symbol, side, playbook, tide, score_band,
                           entry, stop, target1, target2, time_stop_sessions, risk_per_share, rr, p, p_low, p_high, cases,
                           playbook_rate, ev_r, passes, decision, lot_size, lots, risk_rupees, sector, provisional, why FROM _p""")
            con.unregister("_p")
        con.execute("INSERT INTO strategy.run_log VALUES (?, ?, ?, ?, 'ok', ?, ?)",
                    [run_id, started, dt.datetime.now(), as_of,
                     f"stocks={f.symbol.nunique()} cases={len(outc)} act={int((plans.decision == 'act').sum()) if len(plans) else 0} "
                     f"watch={int((cdf.bucket == 'watch').sum()) if len(cdf) else 0} "
                     + " ".join(f"{k}={v}" for k, v in state_counts(cdf).items()), c["version"]])
        executions = execute_previous(con, f, as_of, c)
        snap = snapshot(f, tide, cdf, odds, outc, open_rev, as_of, run_id, c, executions)
        record_decision(con, f, cdf, snap, as_of, run_id, started, c, executions)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise

    export(con, f, tide, snap, as_of, c)
    write_weekly_cards(con, f, wkf, sb, as_of, c)
    S.log_pipeline("run_strategy", "ok", f"run {run_id} as of {as_of} in {time.time() - t0:.0f}s")
    log(f"done in {time.time() - t0:.0f}s")
    return 0


def state_counts(cdf: pd.DataFrame) -> dict:
    """Candidates per state (plan B2), every state listed, setups counted as observed."""
    got = [r["_card"].get("state") or "observed" for r in cdf.to_dict("records")] if len(cdf) else []
    return {k: got.count(k) for k in E.STATES}


def write_weekly_cards(con, f, wkf, sb, as_of, c) -> None:
    """6_pipeline\\state\\weekly_cards.json: the stock tray's card for every scored F&O stock (the weekly picture)."""
    tvmap = dict(con.execute("SELECT symbol, tv_symbol FROM ref.instrument WHERE tv_symbol IS NOT NULL").fetchall())
    cards = weekly.cards(f, wkf, sb, as_of, c, tvmap)
    counts = {}
    for x in cards.values():
        counts[x["category"]] = counts.get(x["category"], 0) + 1
    out = {"as_of": str(as_of)[:10], "generated_at": S.now_ist().strftime("%Y-%m-%d %H:%M"), "sessions": c["weekly"]["sessions"],
           "bands": c["weekly"]["bands"], "weights": c["weekly"]["weights"], "counts": counts,
           "tv_to_nse": {v["tv_symbol"]: k for k, v in cards.items()}, "stocks": cards}
    S.write_json(S.path("pipeline_state") / "weekly_cards.json", jsonable(out))
    log(f"weekly cards: {len(cards)} stocks {counts}")


def card(k: dict, c: dict) -> dict:
    keep = ["symbol", "side", "playbook", "stage", "phase", "tide", "conviction", "side_threshold", "energy", "absorption",
            "sponsorship", "ignition", "entry", "stop", "target1", "target2", "time_stop_sessions", "rr", "p",
            "p_low", "p_high", "break_even", "independent", "cases", "playbook_cases", "playbook_rate", "ev_r", "lots", "lot_size", "risk_rupees",
            "sector", "decision", "reject_reason", "veto", "notes", "trigger_text", "provisional", "score_band", "flags", "why",
            "state", "shares", "notional_rupees", "not_executed", "ev_per_trade", "ev_low", "ev_high", "ev_signals",
            "ev_filled", "conviction_coverage", "event_state"]
    out = {x: k.get(x) for x in keep}
    w = k.get("conviction_weights")
    out["conviction_weights"] = json.loads(w) if isinstance(w, str) else w
    out["state"] = out["state"] or "observed"
    out["futures_flags"] = E.futures_flag_text(k.get("futures_flags"), c)
    out["playbook_name"] = E.playbook_name(k.get("playbook"), k.get("side"))
    return jsonable(out)


FEED_COLUMNS = ("trade_date", "symbol", "open", "high", "low", "close", "volume", "turnover_rs", "delivery_qty",
                "fut_oi_shares", "fut_volume_shares", "in_ban", "in_ban_next")


def feed_revision(f: pd.DataFrame) -> str:
    """A fingerprint of the stored inputs the run read (prices, volumes, delivery, futures OI and the ban)."""
    cols = [x for x in FEED_COLUMNS if x in f.columns]
    h = pd.util.hash_pandas_object(f[cols].sort_values(["symbol", "trade_date"]), index=False).to_numpy()
    return f"inputs sha256:{hashlib.sha256(h.tobytes()).hexdigest()[:16]} ({len(f)} stock-days)"


def previous_plans(con, as_of) -> list[dict]:
    """The hypothetical (or authorised) plans of the newest earlier run, with their evening levels (plan B3)."""
    row = con.execute("SELECT max(run_id) FROM strategy.run_log WHERE status = 'ok' AND as_of < ?",
                      [pd.Timestamp(as_of).date()]).fetchone()
    if not row or row[0] is None:
        return []
    cur = con.execute("""SELECT p.run_id, p.as_of, p.symbol, p.side, p.playbook, p.entry, p.stop, p.target1,
                                p.time_stop_sessions, s.state
                         FROM strategy.trade_plan p JOIN strategy.candidate_state s USING (run_id, symbol, side, playbook)
                         WHERE p.run_id = ? AND s.state IN ('hypothetical', 'authorised')
                         ORDER BY p.symbol, p.side, p.playbook""", [row[0]])
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def execute_previous(con, f, as_of, c) -> list[dict]:
    """Plan B3: the morning execution record of the previous run's hypothetical plans, at the first session after
    their signal (normally this one), under the execution rule. Each is also added to the journal as an outcome of
    the decision that made the plan."""
    out = []
    nxt = X.next_sessions(f["trade_date"])
    for pl in previous_plans(con, as_of):
        bar = X.morning_bar(f[(f.symbol == pl["symbol"]) & (f.trade_date > pd.Timestamp(pl["as_of"]))]
                            .sort_values("trade_date"), nxt.get(pd.Timestamp(pl["as_of"])))
        if bar is None:
            continue                                   # the next session is not in yet: still pending
        plan = {"signal_date": pl["as_of"], "symbol": pl["symbol"], "side": pl["side"], "playbook": pl["playbook"],
                "signal_close": pl["entry"], "stop": pl["stop"], "target": pl["target1"],
                "time_stop_sessions": pl["time_stop_sessions"]}
        rec = X.execute(plan, bar, c)
        out.append(jsonable({**plan, **rec, "run_id": pl["run_id"], "state": pl["state"]}))
        prev = journal.decision_id("strategy", pd.Timestamp(pl["as_of"]).date(),
                                   ["strategy", str(pd.Timestamp(pl["as_of"]).date()), pl["run_id"]])
        try:
            journal.record_outcome(con, prev, pl["symbol"], pl["side"], pl["playbook"], "execution",
                                   S.now_ist(), rec["entry"], out[-1])
        except KeyError:
            pass                                       # a plan made before the journal existed
    return out


def record_decision(con, f, cdf, snap, as_of, run_id, started, c, executions=None) -> str:
    """Plan B1: journal this run's candidates with what the screen is served (inside the run's transaction)."""
    from .. import perf   # build identity (git commit), read once per process
    day = pd.Timestamp(as_of).date()
    close = max(market_calendar.closing_time(day), market_calendar.closing_time(day, futures=True))
    cards = [card(r["_card"], c) for r in cdf.to_dict("records")] if len(cdf) else []
    return journal.record(con, product="strategy", session=day, decided_at=started.astimezone(S.IST),
                          candidates=journal.strategy_candidates(cards),
                          screen_counts=journal.strategy_screen_counts(snap), screen=snap,
                          data_cutoff=dt.datetime.combine(day, close, S.IST), feed_revision=feed_revision(f),
                          calc_version=f"nse-strategy {c['version']}", settings_hash=journal.sha256(c)[:16],
                          build=perf.IDENTITY.get("build"), commit=perf.IDENTITY.get("commit"),
                          detail={"run_id": run_id, "states": snap["states"]},
                          decision_key=["strategy", str(day), run_id], own_transaction=False,
                          executions=executions if executions is not None else [])


def snapshot(f, tide, cdf, odds, outc, open_rev, as_of, run_id, c, executions=None) -> dict:
    """strategy_latest.json, the reply the screen is served. Every candidate is on exactly one list (plan B1/B2):
    act; watch (setups without a veto, and plans that passed every test); rejected (everything else, vetoed
    setups included)."""
    cards = [r["_card"] for r in cdf.to_dict("records")] if len(cdf) else []
    act, watch, rejected = [], [], []
    for k in cards:
        if k.get("decision") == "act":
            act.append(card(k, c))
        elif (k.get("stage") == "setup" and not k.get("veto")) or k.get("decision") in ("frozen", "watch"):
            # a plan that passed every test while "act" is frozen (tracker 17) leads the watch list; a qualified
            # plan that sizing or a limit did not fit stays on it too (plan B2)
            watch.append(card(k, c))
        else:
            rejected.append(card(k, c))
    watch.sort(key=lambda x: -(x.get("conviction") or 0))
    t = tide.sort_values("trade_date").tail(10)
    n_days = f.trade_date.nunique()
    gaps = [
        "Implied volatility (IV rank) is not in NSE's files yet: its weight is shared out.",
        "Results dates are not downloaded: fill config\\results_calendar.csv. Each card's event state is detected (a "
        "result inside the holding window: vetoed), verified none (the calendar lists the stock's next result after the "
        "window) or unknown (check the date yourself); an unknown event is never authorised.",
        f"Conviction is ranked against complete scores (all four ingredients) over the last "
        f"{c['percentile'].get('conviction_rank_sessions', 60)} sessions; each card shows the share of the ingredients "
        f"its score covers and the weights it really used, and a score below "
        f"{c['vetoes'].get('min_conviction_coverage', 1.0):.0%} coverage is vetoed.",
        "OI carried to the close is not read yet: its weight is shared out.",
        f"Odds come from {n_days} sessions of history only, counted as independent cases (overlapping trades once), "
        f"on a prior at break-even: no playbook can act below {c['odds']['min_independent_cases']} independent cases.",
        "Act is frozen until a backtest on real data shows evidence for a playbook: plans that pass every test stay on "
        "the watch list." if c["odds"].get("act_frozen", True) else None,
        f"Past cases and tomorrow's plans follow {X.RULE}: the evening plan is fixed at the close; the morning "
        f"execution record is made at the next session's official open, skipped when there is no open, the open is "
        f"through the stop or beyond the target, or reward to risk at the open is below "
        f"{c['execution']['min_rr_at_entry']:g}. Expected value is the realised mean R per signal (gross; no-fills "
        f"count 0 R); the cards' entry is tonight's close as a reference.",
        "Cash is the execution instrument: the F&O ban and thin futures turnover are futures flags on a card, never "
        "vetoes. Sizes are whole shares for hypothetical (paper) execution only; shorts are not sized, because a cash "
        "short cannot be held overnight.",
    ]
    snap = {
        "as_of": as_of, "run_id": run_id, "generated_at": S.now_ist().strftime("%Y-%m-%d %H:%M"),
        "config_version": c["version"], "provisional": True, "capital_set": bool(c["sizing"].get("capital_rupees")),
        "tide": [jsonable(r) for r in t.to_dict("records")],
        "act": act, "watch": watch, "rejected": rejected, "states": state_counts(cdf),
        "executions": list(executions or []), "execution_rule": X.RULE,
        "open_trades": jsonable(open_rev),
        "odds": jsonable(odds.to_dict("records")) if len(odds) else [],
        "cases": {"total": int(len(outc)), "by_result": jsonable(outc.result.value_counts().to_dict()) if len(outc) else {}},
        "data_gaps": [g for g in gaps if g],
        "act_frozen": bool(c["odds"].get("act_frozen", True)),
    }
    return jsonable(snap)


def export(con, f, tide, snap, as_of, c) -> None:
    state = S.path("pipeline_state")
    state.mkdir(parents=True, exist_ok=True)
    S.write_json(state / "strategy_latest.json", snap)
    act, watch, rejected, open_rev = snap["act"], snap["watch"], snap["rejected"], snap["open_trades"]
    t = tide.sort_values("trade_date").tail(10)

    # daily context for the alerts: one row per scored F&O stock, as of the latest day
    last = f[(f.trade_date == as_of) & f.is_fno]
    exp = {r[0] for r in con.execute("SELECT expiry_date FROM ref.fo_expiry WHERE underlying_type='stock'").fetchall()}
    tide_today = t.iloc[-1].to_dict() if len(t) else {}
    tvmap = dict(con.execute("SELECT symbol, tv_symbol FROM ref.instrument WHERE tv_symbol IS NOT NULL").fetchall())
    ctx = {"as_of": as_of, "tide": jsonable(tide_today), "stock_expiry_dates": sorted(str(x) for x in exp),
           "known_holidays": sorted(d.isoformat() for d in market_calendar.HOLIDAYS), "stocks": {}, "tv_to_nse": {}}
    for _, r in last.iterrows():
        ctx["tv_to_nse"][tvmap.get(r["symbol"], r["symbol"])] = r["symbol"]
        ctx["stocks"][r["symbol"]] = jsonable({
            "tv_symbol": tvmap.get(r["symbol"], r["symbol"]),
            "close": r["close"], "high": r["high"], "low": r["low"], "vwap": r["vwap"], "atr": r["atr_14"],
            "lot_size": r.get("lot_size"), "sector": r.get("tv_sector"),
            "conviction_long": r["conviction_rank_long"], "conviction_short": r["conviction_rank_short"],
            "conviction_raw_long": r["conviction_raw_long"], "conviction_raw_short": r["conviction_raw_short"],
            "weekly_category": r.get("weekly_category"), "weekly_score": r.get("weekly_score"),
            "phase": r["phase"], "direction": r["direction"], "in_ban_next": bool(r.get("in_ban_next") or False),
            "fut_turnover_avg_cr": r.get("fut_turnover_avg_cr"),
            "cooked": bool(r["rvol_20"] > c["vetoes"]["cooked_volume_ratio"] and (r["deliv_rvol_20"] or 9) < 1),
        })
    S.write_json(state / "daily_context.json", jsonable(ctx))
    log(f"snapshots written: act={len(act)} watch={len(watch)} rejected={len(rejected)} open={len(open_rev)}")

