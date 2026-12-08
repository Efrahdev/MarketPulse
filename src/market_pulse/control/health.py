"""Turn raw facts into the health the Control Centre shows. Pure functions: no I/O, no clocks of their own.

Every component reports two separate things:
- process health: is the part running, waiting, stopped or failing (a thread, a connection, a job);
- data health: is the data it is responsible for actually arriving, complete and fresh.
A connected WebSocket with no ticks is process "running" and data "error"; that difference is the point.

States
  process: running | starting | waiting | idle | stopped | error | not_installed | unknown
  data:    ok | warn | error | na (nothing expected now) | unknown (not checked yet)
"""
from datetime import datetime

QUIET_SECONDS = 300       # an instrument with no tick for this long while the market is open is "quiet"
TICK_STALE = 60           # newest tick older than this while open: warning
TICK_DEAD = 120           # ... older than this: error (connection up, no data)
STATUS_STALE = 30         # the collector rewrites its status every 10 s; older than this means it is stuck
VERIFY_EVERY = 300        # Kite session re-checked at most every 5 minutes


def parse(stamp):
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(str(stamp))
    except ValueError:
        return None


def age(stamp, now):
    moment = parse(stamp) if not isinstance(stamp, datetime) else stamp
    if moment is None:
        return None
    return max(0.0, (now - moment).total_seconds())


def clock_text(stamp):
    moment = parse(stamp) if not isinstance(stamp, datetime) else stamp
    return moment.strftime("%H:%M") if moment else "—"


def ago(seconds):
    if seconds is None:
        return "never"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"
    return f"{seconds // 86400} d ago"


def component(process, process_label, data, data_label, **extra):
    """One card. `extra`: last_success, last_success_what, last_error {at, message}, freshness_s,
    freshness_of, recovery, facts [[label, value]], actions {name: enabled}, note."""
    card = {"process": {"state": process, "label": process_label},
            "data": {"state": data, "label": data_label},
            "last_success": None, "last_success_what": None, "last_error": None, "freshness_s": None,
            "freshness_of": None, "recovery": None, "facts": [], "actions": {}, "note": None}
    card.update(extra)
    card["overall"] = overall(process, data)
    return card


def overall(process, data):
    if process == "error" or data == "error":
        return "error"
    if data == "warn" or process in {"starting", "waiting"}:
        return "warn"
    if process == "running" and data in {"ok", "na"}:
        return "ok"
    if process in {"not_installed", "unknown"} or data == "unknown":
        return "unknown" if process != "running" else "warn"
    return "idle"


def error(message, at=None):
    return {"at": at, "message": message} if message else None


# ---- Kite sign-in --------------------------------------------------------------------------------
def auth(state, clock, now, managed=True):
    """`state`: kite_auth.KiteAuth.status() plus Services' instrument loading."""
    stage = state.get("stage", "not_signed_in")
    verified = age(state.get("verified_at"), now)
    facts = []
    if state.get("user"):
        facts.append(["Account", state["user"]])
    if state.get("instruments"):
        facts.append(["Instruments resolved", f"{state['instruments']} live, {state.get('history_jobs', 0)} history"])
    if state.get("signed_in_at"):
        facts.append(["Signed in", clock_text(state["signed_in_at"])])
    actions = {"authenticate": managed and stage not in {"exchanging", "loading_instruments"}}
    last_error = error(state.get("error"), state.get("error_at"))
    if stage == "ready":
        if state.get("verify") == "rejected":
            return component("error", "Session expired", "error", "Kite rejected the saved session",
                             last_success=state.get("verified_ok_at"), last_success_what="last accepted",
                             last_error=last_error, recovery="Sign in again: press Authenticate.",
                             facts=facts, actions=actions)
        data = "ok" if state.get("verify") == "ok" and verified is not None and verified <= VERIFY_EVERY * 2 else "warn"
        label = (f"Kite accepted the session {ago(verified)}" if state.get("verify") == "ok"
                 else "Could not reach Kite to re-check the session" if state.get("verify") == "unreachable"
                 else "Not re-checked yet")
        return component("running", "Signed in", data, label, last_success=state.get("verified_ok_at"),
                         last_success_what="Kite accepted the session", freshness_s=verified,
                         freshness_of="last check with Kite", last_error=last_error, facts=facts,
                         recovery="Kite sessions end at about 6 AM the next day; sign in again each morning.",
                         actions=actions)
    if stage == "waiting_for_browser":
        left = state.get("expires_in_s")
        return component("waiting", "Waiting for you in the Kite tab", "na",
                         f"Approve the login in the Kite tab ({int(left // 60)} min {int(left % 60)} s left)"
                         if left is not None else "Approve the login in the Kite tab",
                         facts=facts, actions={"authenticate": managed}, note=state.get("login_url") and "login_url")
    if stage in {"exchanging", "loading_instruments"}:
        label = "Exchanging the login for a session" if stage == "exchanging" else "Loading Kite's instrument lists"
        return component("starting", label, "na", "Almost there", facts=facts, actions=actions)
    if stage == "failed":
        return component("error", "Sign-in failed", "na", "No Kite session", last_error=last_error,
                         recovery="Check the API key and secret, then press Authenticate again.",
                         facts=facts, actions=actions)
    label = "Sign in from the console window" if not managed else "Not signed in"
    return component("idle", label, "na", "Needed for live prices and Kite history (not for stored data)",
                     last_error=last_error, facts=facts, actions=actions)


# ---- live WebSocket collector -------------------------------------------------------------------
def collector(alive, status, clock, now, freshness=None, signed_in=False, managed=True):
    """`status`: runtime/collector_status.json (written by the collector every 10 s).
    `freshness`: per-instrument tick ages from the running MinuteBuilder (or None)."""
    status = status or {}
    stage = status.get("stage")
    updated = age(status.get("updated_ist"), now)
    newest = age(status.get("last_exchange_ist"), now)
    subscribed = status.get("subscribed") or 0
    seen = status.get("instruments_seen") or 0
    facts = []
    if subscribed:
        facts.append(["Subscribed", f"{subscribed} instruments"])
    if status.get("reconnects"):
        facts.append(["Reconnects today", str(status["reconnects"])])
    if status.get("missing_mappings"):
        facts.append(["Not mapped (by design)", f"{len(status['missing_mappings'])} contracts"])
    if status.get("until_ist"):
        facts.append(["Scheduled stop", clock_text(status["until_ist"])])
    write_errors = status.get("write_errors") or 0
    saved = age(status.get("last_write_ok_ist"), now)
    if status.get("last_write_ok_ist"):
        facts.append(["Last saved to database", ago(saved)])
    can_start = managed and clock.get("collect_possible") and not alive
    actions = {"start": bool(can_start and signed_in), "stop": bool(alive)}
    last_error = None
    if status.get("last_write_error"):
        last_error = error(f"Database write failed ({status['last_write_error']})", status.get("updated_ist"))
    elif status.get("error"):
        last_error = error(status["error"], status.get("updated_ist"))
    elif stage == "reconnecting" and status.get("error_type"):
        last_error = error(f"Connection dropped ({status['error_type']})", status.get("updated_ist"))
    common = dict(last_success=status.get("last_exchange_ist"), last_success_what="newest tick",
                  freshness_s=newest, freshness_of="newest tick", facts=facts, actions=actions,
                  last_error=last_error)

    # process health
    recovery = None
    if alive:
        if updated is not None and updated > STATUS_STALE:
            process, plabel = "error", f"Not reporting (status {int(updated)} s old)"
            recovery = "The collector thread looks stuck. Stop All and start again; Kite history refills the gap."
        elif stage == "collecting":
            process, plabel = "running", "Connected"
        elif stage == "reconnecting":
            process, plabel = "waiting", f"Reconnecting (attempt {status.get('reconnects', 1)})"
            recovery = "Reconnects automatically every 2 to 15 s. Minutes missed are refilled by Kite history."
        else:
            process, plabel = "starting", "Connecting to Kite"
    else:
        if stage == "stopped" and status.get("reason") == "scheduled_end" and _today(status, now):
            process, plabel = "idle", f"Finished for today (scheduled stop {clock_text(status.get('until_ist'))})"
        elif stage == "error" and _today(status, now):
            process, plabel = "error", "Stopped with an error"
            recovery = "Press Start to reconnect. If Kite reports a session error, sign in again first."
        elif stage == "stopped" and _today(status, now):
            process, plabel = "idle", "Stopped; collection saved"
        elif not clock.get("collect_possible"):
            process, plabel = "idle", "Not running (outside collection hours)"
        else:
            process, plabel = "idle", "Not running" if signed_in or not managed else "Not running (sign in first)"

    # data health
    if not alive:
        common["freshness_s"] = None  # a stopped collector has no freshness; the newest tick stays under Last success
        if clock.get("open") and clock.get("collect_possible"):
            data, dlabel = "error", "Market is open but no live prices are being collected"
        else:
            data, dlabel = "na", "No live prices expected now" if not clock.get("open") else "Collector not running"
        if stage in {"collecting", "reconnecting", "connecting"} and updated is not None and updated > STATUS_STALE:
            plabel = "Not running (status left from an earlier run)"
        return component(process, plabel, data, dlabel, recovery=recovery, **common)
    if not clock.get("open"):
        data, dlabel = "na", ("Market closed: no ticks expected" if clock.get("phase") != "pre_open"
                              else "Pre-open: regular ticks start at 09:15")
    elif newest is None or newest > TICK_DEAD:
        data, dlabel = "error", ("Connected, but no ticks received" if newest is None
                                 else f"Connected, but no ticks for {int(newest)} s")
        recovery = recovery or "If this lasts, check Kite's status page; the collector keeps reconnecting."
    else:
        ticking = freshness["ticking"] if freshness else seen
        quiet = len(freshness["quiet"]) if freshness else 0
        never = len(status.get("never_seen") or [])
        dlabel = f"{ticking} of {subscribed} instruments ticked in the last 2 min"
        problems = []
        if newest > TICK_STALE:
            problems.append(f"newest tick {int(newest)} s old")
        if never:
            problems.append(f"{never} never ticked today")
        if quiet:
            problems.append(f"{quiet} quiet for over {QUIET_SECONDS // 60} min")
        data = "warn" if newest > TICK_STALE or never > max(2, subscribed // 100) or quiet > subscribed // 20 else "ok"
        if problems:
            dlabel += " (" + ", ".join(problems) + ")"
    if write_errors:
        data = "error" if (saved or 0) > 120 else "warn" if data != "error" else data
        dlabel += f". Saving is failing ({write_errors} tries); {status.get('unsaved_minutes', 0)} minutes wait in memory"
        recovery = "Writes are retried every 2 to 30 s; nothing is dropped while the app keeps running."
    return component(process, plabel, data, dlabel, recovery=recovery, **common)


def _today(status, now):
    moment = parse(status.get("updated_ist"))
    return moment is not None and moment.date() == now.date()


# ---- Kite minute history ------------------------------------------------------------------------
def history(alive, status, clock, now, coverage=None, signed_in=False, managed=True):
    """`status`: runtime/history_status.json. `coverage`: the integrity check's history section."""
    status = status or {}
    stage = status.get("stage")
    through = status.get("through_ist")
    facts = []
    if status.get("instruments"):
        facts.append(["Instruments", str(status["instruments"])])
    if status.get("rows_received") is not None:
        facts.append(["Rows in last pass", f"{status['rows_received']:,}"])
    if through:
        facts.append(["Requested through", clock_text(through)])
    actions = {"sync": bool(managed and signed_in), "stop": bool(alive)}
    last_error = None
    if status.get("error"):
        last_error = error(status["error"], status.get("updated_ist"))
    elif status.get("failed_requests"):
        last_error = error(f"{status['failed_requests']} requests failed in the last pass", status.get("updated_ist"))
    recovery = None
    if alive:
        if stage == "backfilling":
            process, plabel = "running", f"Downloading missing minutes (through {clock_text(through)})"
        elif stage == "request_errors":
            process, plabel = "running", "Pass finished with failed requests"
            recovery = "Failed windows are requested again on the next pass (within a minute)."
        else:
            process, plabel = "running", "Up to date; checks again every minute"
    elif stage == "authentication_error":
        process, plabel = "error", "Stopped: Kite rejected the session"
        recovery = "Sign in again (Authenticate), then press Sync."
    elif stage == "error":
        process, plabel = "error", "Stopped with an error"
        recovery = "Press Sync to start again. Progress is kept; it resumes where it stopped."
    else:
        process, plabel = "idle", "Not running" if signed_in or not managed else "Not running (sign in first)"
    passed = stage in {"pass_finished", "request_errors"}
    common = dict(last_success=status.get("updated_ist") if passed else None, last_success_what="last pass finished",
                  facts=facts, actions=actions, last_error=last_error)
    if coverage is None:
        return component(process, plabel, "unknown", "Run Data Integrity to measure coverage", recovery=recovery, **common)
    behind, failing, total = coverage.get("behind", 0), coverage.get("failing", 0), coverage.get("instruments", 0)
    target = coverage.get("target_ist")
    if not total:
        data, dlabel = "warn", "No Kite history recorded yet"
    elif behind == 0 and failing == 0:
        data, dlabel = "ok", f"All {total} instruments covered through {clock_text(target)}"
    else:
        parts = []
        if behind:
            parts.append(f"{behind} of {total} instruments not yet covered through {clock_text(target)}")
        if failing:
            parts.append(f"{failing} with a failed last request")
        data = "error" if behind > total // 4 and not alive else "warn"
        dlabel = "; ".join(parts)
        recovery = recovery or ("Kite history is catching up." if alive else "Press Sync to fill the missing minutes.")
    return component(process, plabel, data, dlabel, recovery=recovery,
                     freshness_s=age(coverage.get("oldest_covered_ist"), now) if behind else None,
                     freshness_of="oldest instrument's coverage", **common)


def _iso_row(row):
    """Pipeline log rows say "2026-12-07 21:22:15" (IST, no offset): give them a full ISO time."""
    row = dict(row or {})
    if row.get("at_ist") and "T" not in row["at_ist"]:
        row["at_ist"] = row["at_ist"].replace(" ", "T") + "+05:30"
    return row


# ---- NSE end-of-day pipeline --------------------------------------------------------------------
def nse(nightly, last_run, clock, now, coverage=None, managed=True):
    """`nightly`: pipeline.Nightly.status(); `last_run`: newest 'nightly' rows of runtime/nse_pipeline_log.csv
    ({"last": {...}, "last_ok": {...}}); `coverage`: the integrity check's NSE section."""
    nightly = nightly or {}
    last = _iso_row((last_run or {}).get("last"))
    last_ok = _iso_row((last_run or {}).get("last_ok"))
    lines = nightly.get("lines") or []
    facts = []
    if last:
        facts.append(["Last run", f"{clock_text(last.get('at_ist'))} on {str(last.get('at_ist'))[:10]} ({last.get('detail', '')})"])
    if coverage and coverage.get("strategy_as_of"):
        facts.append(["Strategy as of", coverage["strategy_as_of"]])
    actions = {"update": managed and not nightly.get("running")}
    last_error = None
    if last and last.get("status") != "ok":
        reason = next((line.strip() for line in reversed(lines) if line.startswith("Stopped")), None)
        last_error = error(reason or f"Run stopped ({last.get('detail', '')})", last.get("at_ist"))
    recovery = None
    if nightly.get("running"):
        step = next((line for line in reversed(lines) if line[:2] in {"1/", "2/", "3/", "4/"}), None)
        process, plabel = "running", f"Updating: {step}" if step else "Updating"
    elif last and last.get("status") != "ok":
        process, plabel = "error", "Last run stopped before finishing"
        recovery = ("Usually an NSE file not published yet. Press Update again later this evening; "
                    "files already downloaded are kept.")
    else:
        process, plabel = "idle", "Idle" + (f"; last update finished {clock_text(last_ok.get('at_ist'))}" if last_ok else "")
    common = dict(last_success=last_ok.get("at_ist"), last_success_what="last complete update", facts=facts,
                  actions=actions, last_error=last_error)
    if coverage is None:
        return component(process, plabel, "unknown", "Run Data Integrity to compare with NSE's calendar",
                         recovery=recovery, **common)
    latest, expected = coverage.get("latest_day"), clock.get("nse_expected_day")
    if not latest:
        data, dlabel = "error", "No NSE reports imported yet"
    elif latest >= expected:
        data, dlabel = "ok", f"Up to date: NSE reports imported through {latest}"
        if clock.get("nse_today_pending"):
            dlabel += " (today's files are due this evening)"
    else:
        behind = coverage.get("trading_days_behind", 1)
        data = "warn" if behind <= 1 else "error"
        dlabel = f"Behind: imported through {latest}, NSE has published {expected}"
        recovery = recovery or "Press Update to download and import the missing days."
    return component(process, plabel, data, dlabel, recovery=recovery, **common)


# ---- calculation / intelligence engine ----------------------------------------------------------
def engine(rotation, calc, clock, now, coverage=None):
    """`rotation`: server.rotation.status() or None when the engine is not installed.
    `calc`: the built-in calculations (chart bar store, dashboard pre-build)."""
    calc = calc or {}
    facts = []
    if calc.get("charts") is not None:
        facts.append(["Charts ready in memory", f"{calc['charts']} ({calc.get('chart_mb', 0):.0f} MB)"])
    if calc.get("prebuild_builds") is not None:
        facts.append(["Dashboard pre-builds", f"{calc['prebuild_builds']} built, {calc.get('prebuild_failures', 0)} failed"])
    if rotation is None:
        process = "running" if calc else "unknown"
        return component(process, "Built-in calculations running" if calc else "Unknown", "unknown",
                         "Sector rotation engine not installed yet",
                         note="This slot connects to the Market Intelligence Engine as soon as it is installed.",
                         facts=facts, actions={"run": False})
    stage = rotation.get("stage")
    facts.insert(0, ["Runs", f"{rotation.get('runs', 0)} ({rotation.get('failures', 0)} failed)"])
    if rotation.get("as_of"):
        facts.insert(0, ["Daily snapshot as of", rotation["as_of"][:10]])
    err = rotation.get("last_error")
    last_error = error(err.get("detail"), err.get("at")) if isinstance(err, dict) else error(err)
    actions = {"run": bool(rotation.get("run_now_supported"))}
    if not rotation.get("running"):
        return component("error" if last_error else "stopped", "Engine thread not running", "unknown",
                         rotation.get("detail") or "No snapshot being published", last_error=last_error,
                         last_success=rotation.get("last_success_ist"), last_success_what="last snapshot published",
                         recovery="Stop All and start again to restart the engine.", facts=facts, actions=actions)
    process, plabel = ("starting", "Starting") if stage == "starting" else ("running", "Running")
    if stage == "current":
        data, dlabel = "ok", rotation.get("detail") or "Snapshots current"
    elif stage == "stale":
        data, dlabel = "warn", rotation.get("detail") or "Snapshot is out of date"
    elif stage == "waiting":
        data, dlabel = "na", rotation.get("detail") or "Waiting for its inputs"
    else:
        data, dlabel = "unknown", rotation.get("detail") or (stage or "No status yet")
    expected = clock.get("nse_expected_day")
    if rotation.get("as_of") and expected and rotation["as_of"][:10] < expected and data == "ok" \
            and coverage and (coverage.get("latest_day") or "") >= expected:
        data, dlabel = "warn", f"Daily snapshot as of {rotation['as_of'][:10]}; NSE data is in for {expected}"
    return component(process, plabel, data, dlabel, last_error=last_error,
                     last_success=rotation.get("last_success_ist"), last_success_what="last snapshot published",
                     freshness_s=age(rotation.get("last_success_ist"), now), freshness_of="last snapshot",
                     facts=facts, actions=actions)


# ---- dashboard server ---------------------------------------------------------------------------
def server(answering, identity, perf_rows=None, probe_ms=None, managed=True):
    """`answering`: the port replied. `identity`: /api/build. `perf_rows`: /api/perf summary (last 5 min)."""
    if not answering:
        return component("stopped", "Not running", "na", "Dashboard and charts unavailable",
                         actions={"start": True, "open": False},
                         recovery="Press Start (or START ALL SYSTEMS).")
    identity = identity or {}
    stale_build = bool(identity.get("on_disk")) and identity.get("build") != identity.get("on_disk")
    facts = [["Build", f"{identity.get('build', '?')}" + (f" (files on disk: {identity['on_disk']})" if stale_build else "")],
             ["Process", f"{identity.get('pid', '?')}, started {clock_text(identity.get('started'))}"]]
    requests = [row for row in (perf_rows or []) if row.get("kind") == "request"]
    count = sum(row["count"] for row in requests)
    errors = sum(row.get("errors", 0) for row in requests)
    worst = max((row["p95"] for row in requests), default=None)
    if count:
        facts.append(["Requests (5 min)", f"{count}, slowest page p95 {worst:.0f} ms, {errors} errors"])
    if probe_ms is not None:
        facts.append(["Reply to this check", f"{probe_ms:.0f} ms"])
    data, dlabel = "ok", "Answering"
    if probe_ms is not None and probe_ms > 2000:
        data, dlabel = "warn", f"Slow to answer ({probe_ms / 1000:.1f} s)"
    if errors and count and errors / count > 0.05:
        data, dlabel = "warn", f"{errors} of {count} requests failed in the last 5 minutes"
    recovery = ("The code on disk is newer than the running copy. Stop All, then START ALL to use it."
                if stale_build else None)
    if stale_build and data == "ok":
        data, dlabel = "warn", "Running an older build than the files on disk"
    return component("running", "Serving on 127.0.0.1:8766", data, dlabel, facts=facts, recovery=recovery,
                     actions={"start": False, "open": True}, freshness_s=None,
                     last_success=identity.get("started"), last_success_what="started")
