"""The Strategy page (/api/plans): what the nightly strategy decided after one session's close, read back from the
strategy's own insert-only run tables, for today and for any earlier session in the date menu.

Nothing here computes a signal. Every number comes from rows the nightly run wrote (nse/strategy.py run()):

    strategy.run_log          one row per run: run_id, as_of (the session whose close it read), status
    strategy.candidate        every candidate of a run: stage (triggered | setup | rejected), bucket, why
    strategy.candidate_state  its state (observed | qualified | hypothetical | authorised) and the paper cash size
    strategy.trade_plan       a triggered candidate's evening plan: entry reference (the signal close), stop, targets,
                              time stop, reward to risk, odds, realised expectancy, decision
    journal.outcome           kind 'execution': the morning execution record of a hypothetical plan (plan B3), made by
                              the next session's run at the official open
    strategy.outcome          every non-vetoed trigger played forward on daily bars under the same execution rule
                              (rewritten by each run from the newest data): unfilled, open, win, loss or timeout

A session's plans are those of the newest successful run whose as_of is that session (a re-run the same evening
replaces the earlier run on this page; both stay in the tables). A session with no run says so and names the
newest earlier run; it never shows another session's plans as its own.

The forward test is the triggered plans: each was fixed at the signal close, before the next open, and its result
is followed from the next session on. strategy.outcome is the record the odds are learned from, so the page shows
it for every triggered plan, also the ones the odds gate rejected (with fewer than 30 independent past cases every
plan is rejected, by design). A played-forward row whose stop, target or time stop differs from the frozen plan
(the code or the corporate-action register changed since) is flagged, never silently used.
"""
from datetime import date
import json

from market_pulse.nse import engine as E
from market_pulse.nse import execution as X

TRACK_RUNS = 40          # sessions in the track record table (newest first, up to the session on screen)
TRIGGERED = ("triggered", "rejected")      # strategy.candidate stages that carry an evening plan
# Playbooks and lenses removed on 15 Dec 2026 (tracker 19). Runs before that keep them in their insert-only rows; the
# page names them and marks them retired instead of showing a raw id or presenting them as current rules.
RETIRED_PLAYBOOKS = {("trapped_short_squeeze", "long"): "Trapped-short squeeze",
                     ("trapped_short_squeeze", "short"): "Trapped-long squeeze"}
RETIRED_WORDS = ("Last 90", "Algo Trail", "trapped", "Fuel")


def _has(conn, schema, table):
    return bool(conn.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema=? AND table_name=?",
                             [schema, table]).fetchone()[0])


def _rows(cursor):
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _json(text, default=None):
    if text is None:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def _same(a, b, tol=1e-6):
    a, b = _num(a), _num(b)
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def runs(conn):
    """Successful runs, newest session first, one per session (its newest run)."""
    if not _has(conn, "strategy", "run_log"):
        return []
    return _rows(conn.execute("""
        SELECT run_id, as_of, started_at, finished_at, detail, config_version FROM (
            SELECT *, row_number() OVER (PARTITION BY as_of ORDER BY run_id DESC) AS k
            FROM strategy.run_log WHERE status = 'ok') WHERE k = 1
        ORDER BY as_of DESC"""))


def _candidates(conn, run_id):
    has_state, has_plan = _has(conn, "strategy", "candidate_state"), _has(conn, "strategy", "trade_plan")
    state_cols = ("s.state, s.futures_flags, s.shares, s.notional_rupees, s.risk_rupees AS paper_risk_rupees, "
                  "s.not_executed, s.event_state, s.conviction_coverage, s.conviction_weights" if has_state else
                  "NULL AS state, NULL AS futures_flags, NULL AS shares, NULL AS notional_rupees, "
                  "NULL AS paper_risk_rupees, NULL AS not_executed, NULL AS event_state, NULL AS conviction_coverage, "
                  "NULL AS conviction_weights")
    plan_cols = ("p.entry, p.stop, p.target1, p.target2, p.time_stop_sessions, p.risk_per_share, p.rr, p.p, p.p_low, "
                 "p.p_high, p.cases, p.playbook_rate, p.ev_r, p.passes, p.decision, p.score_band, p.sector, "
                 "p.provisional, p.why AS plan_why" if has_plan else
                 "NULL AS entry, NULL AS stop, NULL AS target1, NULL AS target2, NULL AS time_stop_sessions, "
                 "NULL AS risk_per_share, NULL AS rr, NULL AS p, NULL AS p_low, NULL AS p_high, NULL AS cases, "
                 "NULL AS playbook_rate, NULL AS ev_r, NULL AS passes, NULL AS decision, NULL AS score_band, "
                 "NULL AS sector, NULL AS provisional, NULL AS plan_why")
    joins = ((" LEFT JOIN strategy.candidate_state s USING (run_id, symbol, side, playbook)" if has_state else "")
             + (" LEFT JOIN strategy.trade_plan p USING (run_id, symbol, side, playbook)" if has_plan else ""))
    return _rows(conn.execute(f"""
        SELECT c.symbol, c.side, c.playbook, c.stage, c.bucket, c.phase, c.tide, c.conviction, c.side_threshold,
               c.energy, c.absorption, c.sponsorship, c.ignition, c.trigger_text, c.reject_reason, c.why,
               {state_cols}, {plan_cols}
        FROM strategy.candidate c{joins}
        WHERE c.run_id = ? ORDER BY c.symbol, c.side, c.playbook""", [run_id]))


def _executions(conn, day, run_id):
    """Morning execution records of this run's hypothetical plans, by (symbol, side, playbook)."""
    if not _has(conn, "journal", "outcome"):
        return {}
    from market_pulse import journal
    did = journal.decision_id("strategy", day, ["strategy", str(day), run_id])
    out = {}
    for symbol, side, detail, payload in conn.execute(
            "SELECT symbol, side, detail, payload FROM journal.outcome WHERE decision_id = ? AND kind = 'execution'",
            [did]).fetchall():
        out[(symbol, side, detail)] = _json(payload, {})
    return out


def _outcomes(conn, day):
    """Played-forward rows of the session's triggers, by (symbol, side, playbook)."""
    if not _has(conn, "strategy", "outcome"):
        return {}
    cols = {r[0] for r in conn.execute("""SELECT column_name FROM information_schema.columns
                                          WHERE table_schema='strategy' AND table_name='outcome'""").fetchall()}
    extra = ", ".join(c for c in ("execution_date", "rr_at_entry", "skip_reason") if c in cols)
    rows = _rows(conn.execute(f"""
        SELECT symbol, side, playbook, entry, stop, target, time_stop_sessions, exit_date, exit_price, result,
               r_multiple, sessions_held{', ' + extra if extra else ''}
        FROM strategy.outcome WHERE signal_date = ?""", [day]))
    return {(r["symbol"], r["side"], r["playbook"]): r for r in rows}


def _retired_text(value):
    """A stored sentence that names a retired signal, marked as such (the words stay as the run wrote them)."""
    if isinstance(value, str) and any(w.lower() in value.lower() for w in RETIRED_WORDS):
        return value + " (retired signal, 15 Dec 2026)"
    if isinstance(value, list):
        return [_retired_text(v) for v in value]
    return value


def _card(row, executions, outcomes):
    key = (row["symbol"], row["side"], row["playbook"])
    why = _json(row.pop("why"), {}) or {}
    plan_why = _json(row.pop("plan_why"), None)
    flags = row.get("futures_flags")
    retired = RETIRED_PLAYBOOKS.get((row["playbook"], row["side"]))
    for k in ("reject_reason", "trigger_text", "not_executed"):
        row[k] = _retired_text(row.get(k))
    card = {**row, "playbook_name": retired + " (retired)" if retired else E.playbook_name(row["playbook"], row["side"]),
            "retired": bool(retired),
            "conviction_weights": _json(row.get("conviction_weights"), row.get("conviction_weights")),
            "futures_flags": [x for x in (flags or "").split(",") if x],
            "why": {"odds": why.get("odds") or (plan_why or {}).get("odds"),
                    "evidence": _retired_text(why.get("evidence")), "notes": _retired_text(why.get("notes"))},
            "state": row.get("state") or "observed"}
    if card["conviction_weights"] is None:
        card.pop("conviction_weights")
    # Passed = the stored analytical verdict (trade_plan.passes). Before 15 Dec (plan B2) sizing and limits could
    # still decide a passing plan "rejected" (e.g. "one lot already breaks the risk limit"); the decision and its
    # reason are shown as stored, beside the verdict.
    card["passed"] = bool(row["passes"]) if row.get("passes") is not None else row["stage"] == "triggered"
    # A target on the wrong side of the entry reference (reward to risk at or below 0) is no plan to follow.
    card["wrong_side_target"] = row.get("rr") is not None and row["rr"] <= 0
    ex = executions.get(key)
    if ex:
        card["execution"] = {k: ex.get(k) for k in ("execution_date", "open", "filled", "reason", "rr_at_entry", "entry")}
    out = outcomes.get(key)
    if out:
        matches = (_same(out.get("stop"), row.get("stop")) and _same(out.get("target"), row.get("target1"))
                   and (out.get("time_stop_sessions") == row.get("time_stop_sessions")))
        card["outcome"] = {**{k: out.get(k) for k in ("result", "exit_date", "exit_price", "r_multiple", "sessions_held",
                                                       "execution_date", "rr_at_entry", "skip_reason")},
                           "entry": out.get("entry"), "matches_plan": bool(matches)}
        if not ex and out.get("execution_date") is not None:
            filled = out.get("result") not in ("unfilled",)
            card["execution"] = {"execution_date": out.get("execution_date"), "open": out.get("entry") if filled else None,
                                 "filled": filled, "reason": out.get("skip_reason"),
                                 "rr_at_entry": out.get("rr_at_entry"), "entry": out.get("entry") if filled else None,
                                 "from": "played forward"}
    return card


def track(conn, through, limit=TRACK_RUNS):
    """Per session up to `through` (newest first): the run's triggered plans and how they have played out so far."""
    if not (_has(conn, "strategy", "run_log") and _has(conn, "strategy", "candidate")):
        return []
    has_out, has_state = _has(conn, "strategy", "outcome"), _has(conn, "strategy", "candidate_state")
    has_plan = _has(conn, "strategy", "trade_plan")
    plan_join = (" LEFT JOIN strategy.trade_plan p ON p.run_id = c.run_id AND p.symbol = c.symbol AND p.side = c.side "
                 "AND p.playbook = c.playbook") if has_plan else ""
    passed = "coalesce(p.passes, c.stage = 'triggered')" if has_plan else "c.stage = 'triggered'"
    out_join = (" LEFT JOIN strategy.outcome o ON o.signal_date = c.as_of AND o.symbol = c.symbol AND o.side = c.side "
                "AND o.playbook = c.playbook") if has_out else ""
    st_join = (" LEFT JOIN strategy.candidate_state s ON s.run_id = c.run_id AND s.symbol = c.symbol AND s.side = c.side "
               "AND s.playbook = c.playbook") if has_state else ""
    result = "o.result" if has_out else "NULL"
    r_mult = "o.r_multiple" if has_out else "NULL"
    state = "s.state" if has_state else "NULL"
    rows = _rows(conn.execute(f"""
        WITH latest AS (
            SELECT run_id, as_of FROM (
                SELECT run_id, as_of, row_number() OVER (PARTITION BY as_of ORDER BY run_id DESC) AS k
                FROM strategy.run_log WHERE status = 'ok' AND as_of <= ?) WHERE k = 1
            ORDER BY as_of DESC LIMIT ?)
        SELECT l.as_of AS session,
               count(c.symbol) FILTER (WHERE c.stage IN ('triggered', 'rejected')) AS triggered,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {passed}) AS passed,
               count(*) FILTER (WHERE {state} IN ('hypothetical', 'authorised')) AS paper,
               count(*) FILTER (WHERE c.stage = 'setup') AS setups,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {result} = 'win') AS wins,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {result} = 'loss') AS losses,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {result} = 'timeout') AS timeouts,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {result} = 'open') AS still_open,
               count(*) FILTER (WHERE c.stage IN ('triggered', 'rejected') AND {result} = 'unfilled') AS unfilled,
               sum({r_mult}) FILTER (WHERE c.stage IN ('triggered', 'rejected')
                                       AND {result} IN ('win', 'loss', 'timeout')) AS r_sum
        FROM latest l LEFT JOIN strategy.candidate c ON c.run_id = l.run_id{st_join}{plan_join}{out_join}
        GROUP BY l.as_of ORDER BY l.as_of DESC""", [through, limit]))
    for r in rows:
        done = r["wins"] + r["losses"] + r["timeouts"]
        r["finished"] = done
        r["r_mean"] = (r["r_sum"] / done) if done and r["r_sum"] is not None else None
    return rows


def rules(c):
    """The playbooks' rules as the engine applies them (nse/engine.py playbook_rows, gate, decide; execution.py),
    with tonight's configured numbers. Text only: the engine, not this list, decides."""
    pb, ph, o, ex = c["playbooks"], c.get("phases", {}), c["odds"], c["execution"]
    v = c.get("vetoes", {})
    cb, sr, mp, sb = (pb.get(k, {}) for k in ("coiled_breakout", "shakeout_reclaim", "markup_pullback", "steady_buildup"))
    out = []
    if cb:
        out.append({"playbook": "coiled_breakout", "long": E.playbook_name("coiled_breakout", "long"),
                    "short": E.playbook_name("coiled_breakout", "short"),
                    "setup": f"At least {cb['base_min_sessions']} sessions in a base, with absorption and sponsorship "
                             f"both at least {cb['absorption_min']} on that side.",
                    "trigger": "The day after a qualifying base: an ignition day (close beyond the 20-day range on "
                               f"{ph.get('ignition_rvol', '?')}x volume with a delivery spike or OI build-up).",
                    "stop": f"Middle of the 20-day base, {cb['stop_atr_buffer']} ATR beyond it.",
                    "target": "The base height added beyond the base edge (measured move).",
                    "time_stop": f"{cb['time_stop_sessions']} sessions."})
    if sr:
        out.append({"playbook": "shakeout_reclaim", "long": E.playbook_name("shakeout_reclaim", "long"),
                    "short": E.playbook_name("shakeout_reclaim", "short"),
                    "setup": f"A close through the base edge on below-normal delivery with absorption at least "
                             f"{sr['absorption_min']}.",
                    "trigger": f"A close back inside the base within {ph.get('shakeout_reclaim_days', '?')} sessions, "
                               f"with futures OI steady (one-day change within {sr['oi_steady_max_pct']}%).",
                    "stop": f"The shakeout extreme, {sr['stop_atr_buffer']} ATR beyond it.",
                    "target": "First the far base edge, then one base height beyond it.",
                    "time_stop": f"{sr['time_stop_sessions']} sessions."})
    if mp:
        out.append({"playbook": "markup_pullback", "long": E.playbook_name("markup_pullback", "long"),
                    "short": E.playbook_name("markup_pullback", "short"),
                    "setup": f"A markup (markdown) in the last sessions, then a dip to within {mp['dip_tolerance_pct']}% "
                             f"of the 20-day average on volume and delivery below normal and OI steady "
                             f"(within {mp['oi_steady_max_pct']}%).",
                    "trigger": "A close beyond the previous session's high (low) after such a dip in the last "
                               f"{mp['dip_lookback']} sessions.",
                    "stop": f"The dip's extreme, {mp['stop_atr_buffer']} ATR beyond it.",
                    "target": "The 20-session high (low) before the signal; then trail.",
                    "time_stop": f"{mp['time_stop_sessions']} sessions."})
    if sb:
        out.append({"playbook": "steady_buildup", "long": E.playbook_name("steady_buildup", "long"),
                    "short": E.playbook_name("steady_buildup", "short"),
                    "setup": "A steady futures OI build-up on that side with a score of 50 or more, read on the day's "
                             "last scan.",
                    "trigger": f"The build-up is strong with a score of at least {sb['min_score']}, the close beyond "
                               "the day's VWAP and the previous close, and the weekly picture not against it.",
                    "stop": f"The day's low (high), {sb['stop_atr_buffer']} ATR beyond it, never more than "
                            f"{sb['max_stop_atr']} ATR from the close.",
                    "target": f"{sb['target_atr']} ATR from the close.",
                    "time_stop": f"{sb['time_stop_sessions']} sessions."})
    common = {
        "entry": f"The evening plan uses the signal close as its reference. {ex['rule']}: decided at the next "
                 f"session's official open, filled there; skipped when there is no open, the open is at or through "
                 f"the stop or beyond the target, or reward to risk at the open is below {ex['min_rr_at_entry']:g}.",
        "exit": "Whichever comes first on daily bars: the stop, the target, or the time stop at that session's close. "
                f"A day that touches both counts as a {o.get('same_day_stop_and_target', 'loss')}.",
        "passes": f"A plan passes when it has no veto, its conviction clears the tide's bar, the target is beyond the "
                  f"entry, its playbook has at least {o['min_independent_cases']} independent past cases, realised "
                  f"expectancy is at least {o['min_expected_value_r']:g}R per signal and the low end of its win range "
                  f"beats break-even.",
        "vetoes": "Cooked volume (over " + str(v.get("cooked_volume_ratio", "?")) + "x normal on delivery below "
                  "normal), a pump in a thin stock, incomplete conviction, results inside the holding window, strong "
                  "cases on both sides, or the weekly picture against an intraday playbook.",
        "act": "Act is frozen until a backtest on real data shows evidence for a playbook: a plan that passes stays on "
               "the watch list, and its cash size is paper only." if o.get("act_frozen", True) else
               "A plan that passes is decided act.",
        "costs": "Odds and expectancy are gross; brokerage, taxes and slippage are counted only in the backtest.",
    }
    return {"playbooks": out, "common": common}


def read(conn, day, c, latest_snapshot=None):
    """The page's reply for one session."""
    all_runs = runs(conn)
    run = next((r for r in all_runs if r["as_of"] == day), None)
    earlier = next((r for r in all_runs if r["as_of"] < day), None)
    later = next((r for r in reversed(all_runs) if r["as_of"] > day), None)
    reply = {"session": day, "sessions": [r["as_of"] for r in all_runs[:120]],
             "act_frozen": bool(c["odds"].get("act_frozen", True)), "execution_rule": X.RULE,
             "config_version": c.get("version"), "capital_rupees": c.get("sizing", {}).get("capital_rupees"),
             "rules": rules(c), "run": None, "earlier": earlier and earlier["as_of"], "later": later and later["as_of"],
             "plans": [], "setups": [], "vetoed": [], "counts": {}, "track": track(conn, day)}
    if run is None:
        return reply
    reply["run"] = {k: run[k] for k in ("run_id", "as_of", "started_at", "finished_at", "detail", "config_version")}
    executions, outcomes = _executions(conn, day, run["run_id"]), _outcomes(conn, day)
    for row in _candidates(conn, run["run_id"]):
        card = _card(row, executions, outcomes)
        if row["stage"] in TRIGGERED:
            reply["plans"].append(card)
        elif row["stage"] == "setup" and not row.get("reject_reason"):
            reply["setups"].append(card)
        else:
            reply["vetoed"].append(card)
    reply["plans"].sort(key=lambda k: (k["wrong_side_target"], not k["passed"], -(k.get("conviction") or 0),
                                       k["symbol"]))
    reply["setups"].sort(key=lambda k: (-(k.get("conviction") or 0), k["symbol"]))
    reply["vetoed"].sort(key=lambda k: k["symbol"])
    states = {}
    for k in reply["plans"] + reply["setups"] + reply["vetoed"]:
        states[k["state"]] = states.get(k["state"], 0) + 1
    reply["counts"] = {"plans": len(reply["plans"]), "passed": sum(k["passed"] for k in reply["plans"]),
                       "wrong_side_target": sum(k["wrong_side_target"] for k in reply["plans"]),
                       "setups": len(reply["setups"]), "vetoed": len(reply["vetoed"]), "states": states}
    snap = latest_snapshot or {}
    if str(snap.get("as_of", ""))[:10] == str(day) and snap.get("run_id") == run["run_id"]:
        reply["data_gaps"] = snap.get("data_gaps") or []
        reply["tide"] = (snap.get("tide") or [])[-1:] or []
    return reply
