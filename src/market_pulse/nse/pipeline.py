"""Run the nightly NSE workflow using the application's existing DuckDB owner."""
from collections import deque
from datetime import date
from decimal import Decimal, InvalidOperation
from threading import Event, RLock, Thread
import json

from market_pulse import market_calendar, oi_states
from market_pulse.revisions import REVISIONS

from . import build_clean, download, inbox, load_raw, settings as S, strategy


# Columns renamed in place (tracker 20: neutral price-OI state names, market_pulse/oi_states.py). Run before the
# schema files so their views and indexes see the new names; rows are kept.
RENAMED = tuple(("sig", "stock_oi_1d", f"{old}_days_20", f"{new}_days_20") for old, new in oi_states.FORMER.items()) + tuple(
    ("sig", "stock_setup_1d", f"first_{old}", f"first_{new}") for old, new in oi_states.FORMER.items()
    if new in (oi_states.PRICE_UP_OI_UP, oi_states.PRICE_DOWN_OI_UP))


def migrate(db):
    """Rename old columns and stored state values to the neutral names. Idempotent: a renamed column or a
    rewritten value is left alone, and a database without the tables is untouched."""
    cols = {(s, t, c) for s, t, c in db.execute(
        "SELECT table_schema, table_name, column_name FROM information_schema.columns").fetchall()}
    for schema, table, old, new in RENAMED:
        if (schema, table, old) in cols and (schema, table, new) not in cols:
            db.execute(f'ALTER TABLE {schema}.{table} RENAME COLUMN "{old}" TO "{new}"')
    if ("sig", "stock_oi_1d", "buildup") in cols:
        for old, new in oi_states.FORMER.items():
            db.execute("UPDATE sig.stock_oi_1d SET buildup = ? WHERE buildup = ?", [new, old])


def init(db):
    migrate(db)
    for key in ("schema_sql", "strategy_schema_sql"):
        db.execute(S.path(key).read_text(encoding="utf-8"))
    S.path("inbox").mkdir(parents=True, exist_ok=True)


def read_snapshot(name):
    try:
        return json.loads((S.path("pipeline_state") / name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


class Nightly:
    # Market hours (market_calendar.heavy_work_paused, 17 Dec 2026): a run asked for from the Setup page or the
    # Control Centre is queued and starts by itself at heavy_work_until; `force` runs it now anyway. The waiter
    # re-reads the clock at least every QUEUE_POLL seconds.
    QUEUE_POLL = 30.0

    def __init__(self, db, clock=None):
        self.db = db
        self.clock = clock or S.now_ist
        self.lock = RLock()
        self.worker = None
        self.queued = None        # {"mode", "allow_missing", "offline", "starts_at"} while a run waits for the hours
        self.queue_wake = Event()  # set on cancel (and by tests) to make the waiter re-check at once
        last_run = read_snapshot("nightly_status.json")
        if not last_run:
            latest = read_snapshot("strategy_latest.json").get("as_of")
            if latest:
                last_run = {"lines": [f"The latest saved NSE strategy covers {latest}."]}
        self.lines = deque(last_run.get("lines", []), maxlen=200)
        self.started, self.mode, self.rc = (last_run.get(key) for key in ("started", "mode", "rc"))
        self.revision = 0

    def status(self):
        with self.lock:
            queued = dict(self.queued, starts_at=self.queued["starts_at"].strftime("%H:%M")) if self.queued else None
            return {"running": self.worker is not None, "mode": self.mode, "started": self.started,
                    "rc": self.rc, "lines": list(self.lines), "queued": queued}

    def start(self, mode, *, allow_missing=False, offline=False, force=False):
        """Start the run now, or in market hours queue it for heavy_work_until (unless `force`)."""
        if mode not in {"full", "strategy"}:
            raise ValueError("Choose the full EOD workflow or strategy only.")
        now = self.clock()
        with self.lock:
            if self.worker:
                raise ValueError("The nightly workflow is already running.")
            if not force and market_calendar.heavy_work_paused(now):
                fresh = self.queued is None
                self.queued = {"mode": mode, "allow_missing": allow_missing, "offline": offline,
                               "starts_at": market_calendar.heavy_work_resumes(now)}
                if fresh:
                    Thread(target=self._wait_for_hours, name="nse-nightly-queue", daemon=True).start()
                return self.status()
            self.queued = None
            self.queue_wake.set()
            self.lines.clear()
            self.mode, self.started, self.rc = mode, now.strftime("%H:%M:%S"), None
            self.worker = Thread(target=self.run, args=(mode, allow_missing, offline), name="nse-nightly")
            self.worker.start()
            return self.status()

    def cancel(self):
        """Drop a queued run. A run already going is not stopped."""
        with self.lock:
            had, self.queued = self.queued is not None, None
            self.queue_wake.set()
        return {**self.status(), "cancelled": had}

    def _wait_for_hours(self):
        while True:
            with self.lock:
                job = self.queued
                if job is None:
                    return
                self.queue_wake.clear()
            if not market_calendar.heavy_work_paused(self.clock()):
                with self.lock:
                    if self.queued is not job or self.worker:
                        return
                try:
                    self.start(job["mode"], allow_missing=job["allow_missing"], offline=job["offline"], force=True)
                except ValueError:
                    pass
                return
            self.queue_wake.wait(self.QUEUE_POLL)

    def write_progress(self, message):
        with self.lock:
            self.lines.append(message)

    def save_capital(self, raw):
        try:
            capital = None if raw in (None, "") else Decimal(str(raw))
            if capital is not None and (not capital.is_finite() or not 0 < capital <= Decimal("1e15")):
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError("Capital must be a positive amount in rupees.") from None
        with self.lock:
            if self.worker:
                raise ValueError("Wait for the nightly workflow to finish before saving capital.")
            target = S.path("strategy_config")
            rules = json.loads(target.read_text(encoding="utf-8"))
            old = rules["sizing"].get("capital_rupees")
            value = float(capital) if capital is not None else None
            rules["sizing"]["capital_rupees"] = value
            S.write_json(target, rules)
            S.log_pipeline("set_capital", "ok", f"capital {old} -> {value}")
            self.revision += 1
            REVISIONS.saved_eod()
            return {"ok": True, "capital": value, "previous": old}

    def run(self, mode, allow_missing, offline):
        token = S.progress_sink.set(self.write_progress)
        rc = 1
        try:
            rc = self.run_steps(mode, allow_missing, offline)
        except Exception as exc:
            S.progress(f"Nightly workflow stopped: {exc}")
        finally:
            try:
                S.log_pipeline("nightly", "ok" if rc == 0 else "stopped", f"{mode}: code {rc}")
            finally:
                S.progress_sink.reset(token)
                with self.lock:
                    self.rc, self.worker = rc, None
                    self.revision += 1
                    REVISIONS.saved_eod()
                    status_path = S.path("pipeline_state") / "nightly_status.json"
                    status_path.parent.mkdir(parents=True, exist_ok=True)
                    S.write_json(status_path, self.status())

    def run_steps(self, mode, allow_missing, offline):
        partial = False
        hold = None  # today, while NSE has not published all of its reports: its files are not imported yet
        if mode == "full":
            failures = inbox.collect()
            for failure in failures:
                S.progress(f"  Inbox {failure}")
            if failures and not allow_missing:
                S.progress("Stopped before import. An inbox file failed validation.")
                return 2
            partial = bool(failures)
        if mode == "full" and not offline:
            S.progress("1/4 Download and validate NSE reports")
            days = download.days_to_process(date.fromisoformat(S.settings()["history_start"]), S.today_ist())
            report = download.run(days, final_pass=False, dry_run=False)
            for row in report["missing"]:
                S.progress(f"{row['date']} {row['source']}: {row['status']}")
            # Today's reports before NSE publishes them are expected, not a failure: they must not stop the
            # earlier days already downloaded from being imported (7 Dec 2026: 4 Dec's files sat unloaded all
            # day). Today itself waits, whole, for a later run: none of its files is imported until all are out.
            partial |= any(row not in report["pending"] for row in report["missing"])
            if report["pending"] and not allow_missing:
                hold = min(date.fromisoformat(row["date"]) for row in report["pending"])
                S.progress(f"{hold}: not all of today's reports are published yet. The days before it are "
                           "imported now; run again tonight for today.")
            if partial and not allow_missing:
                S.progress("Stopped before import. One or more NSE reports are missing.")
                return 2
        else:
            S.progress("1/4 Using the reports already on disk")

        with self.db.cursor() as conn:
            if mode == "full":
                S.progress("2/4 Validate and import NSE reports into DuckDB")
                loaded = load_raw.load_all(conn, before=hold)
                failed = sum(row["failed"] for row in loaded.values())
                if failed and not allow_missing:
                    S.progress(f"Stopped before rebuild: {failed} reports failed validation.")
                    return 2
                partial |= bool(failed)
            else:
                S.progress("2/4 Reusing the imported NSE reports")
            if not conn.execute("SELECT 1 FROM raw.cash_bhavcopy_1d LIMIT 1").fetchone():
                S.progress("Import NSE reports before running the strategy.")
                return 2

            S.progress("3/4 Rebuild the daily tables")
            conn.execute("BEGIN")
            try:
                build_clean.build_ref(conn)
                build_clean.build_clean(conn)
                for problem in build_clean.checks(conn):
                    S.progress(f"Check: {problem}")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

            S.progress("4/4 Rebuild the strategy and weekly stock cards")
            strategy.run(conn)
        S.progress("Finished with missing reports." if partial else "Finished. The dashboard will refresh.")
        return 2 if partial else 0

    def join(self):
        with self.lock:
            worker = self.worker
        if worker:
            worker.join()
