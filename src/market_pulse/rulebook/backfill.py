"""History backfill for the rulebook. Runs on Arhaan's PC (this cloud session cannot reach nseindia.com).

    python -I -m market_pulse.rulebook.backfill all --start 2020-01-01 --end 2026-08-31
    python -I -m market_pulse.rulebook.backfill download --start 2020-01-01 --end 2026-08-31 --dry-run
    python -I -m market_pulse.rulebook.backfill load|build|coverage

What it does, in order:
1. download: every weekday in the range, plus the weekend sessions in config/rulebook_sessions.json,
   into the same data/nse/daily folders the nightly downloader uses, with its rules (never overwrite,
   check the date inside each file, no retry on wrong content). A weekday whose cash bhavcopy is
   "not found" is a holiday and the rest of that day is skipped. At most one file a second.
   NSE changed both bhavcopies on 8 July 2024. Before that the old files are used
   (cmDDMONYYYYbhav.csv.zip, foDDMONYYYYbhav.csv.zip, saved in *_old folders); from then the UDiFF
   files. 5 July 2024 exists in both formats and both are fetched, as a parity check.
2. load: into a separate research database (default data/research/rulebook.duckdb), never the app's
   own database, so research and production stay apart. Old-format rows are mapped into the UDiFF
   raw tables, so the existing build code serves both eras unchanged.
3. build: the existing ref/clean build, then the short sessions are marked (kept out of every window,
   their move folded into the next session by pit.py). Any session with market turnover below 30% of
   the previous 20 sessions' median is marked short too and reported, so an unlisted short session
   cannot pass as a normal day.
4. coverage: a report of what the history holds and what is missing, written to runtime/rulebook.

Known limits, reported rather than hidden:
- Old F&O files have no lot size and no underlying price, so futures volume in shares and the
  bhavcopy basis are unknown before 8 July 2024 (open interest is in shares in both formats). The
  basis lens computes its own basis from the cash close.
- Bhavcopies list every stock that traded that day, including ones later delisted, so prices are free
  of survivorship. Index membership lists are only available as of today; step 5 deals with that.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import statistics
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd

from market_pulse.nse import download, load_raw, settings as S

UDIFF_FROM = dt.date(2024, 7, 8)       # first day the old bhavcopies were no longer published
PARITY_DAY = dt.date(2024, 7, 5)       # published in both formats
SESSIONS_CONFIG = S.ROOT / "config" / "rulebook_sessions.json"
DEFAULT_DB = S.ROOT / "data" / "research" / "rulebook.duckdb"
REPORT_DIR = S.ROOT / "runtime" / "rulebook"
BACKFILL_LOG = "data/nse/backfill_log.csv"
SHORT_TURNOVER_RATIO = 0.30
SHORT_LOOKBACK = 20
OLD_FO_TYPES = {"FUTSTK": "STF", "FUTIDX": "IDF", "OPTSTK": "STO", "OPTIDX": "IDO"}


# ----------------------------------------------------------------------------- session config
def session_config(path: Path = SESSIONS_CONFIG) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    short = {dt.date.fromisoformat(r["date"]): r["kind"] for r in data.get("short_sessions", [])}
    extra = {dt.date.fromisoformat(r["date"]) for r in data.get("extra_sessions", [])}
    if short.keys() & extra:
        raise ValueError("A day cannot be both a short and a full extra session")
    if any(kind not in ("muhurat", "short") for kind in short.values()):
        raise ValueError("Short session kind must be muhurat or short")
    return {"short": short, "extra": extra}


def candidate_days(start: dt.date, end: dt.date, cfg: dict) -> list[dt.date]:
    """Weekdays plus configured weekend sessions. Holidays fall out when NSE has no cash file."""
    out, d = [], start
    special = set(cfg["short"]) | cfg["extra"]
    while d <= end:
        if d.weekday() < 5 or d in special:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


# ----------------------------------------------------------------------------- old-format files
def _mon(d: dt.date) -> str:
    return f"{d:%b}".upper()


def _old_rows(body_or_text) -> list[dict]:
    text = download._zip_first_member(body_or_text) if isinstance(body_or_text, bytes) else body_or_text
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        rows.append({(k or "").strip().upper(): (v or "").strip() for k, v in r.items() if k})
    return rows


def _old_date(value: str) -> dt.date | None:
    value = value.strip().title()
    for fmt in ("%d-%b-%Y", "%d-%b-%y"):
        try:
            return dt.datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    return None


def chk_old(body, d, p):
    rows = _old_rows(body)
    if not rows or "TIMESTAMP" not in rows[0]:
        raise download.CheckFailed("bad_content", "no TIMESTAMP column")
    dates = {_old_date(r["TIMESTAMP"]) for r in rows if r.get("TIMESTAMP")} - {None}
    if dates != {d}:
        raise download.CheckFailed("wrong_date", f"TIMESTAMP values {sorted(dates)}, expected {d}")


OLD_CASH = download.Source(
    "cash_bhavcopy_old", "cash_bhavcopy_old",
    lambda d: f"/content/historical/EQUITIES/{d:%Y}/{_mon(d)}/cm{d:%d}{_mon(d)}{d:%Y}bhav.csv.zip", chk_old)
OLD_FO = download.Source(
    "fo_bhavcopy_old", "fo_bhavcopy_old",
    lambda d: f"/content/historical/DERIVATIVES/{d:%Y}/{_mon(d)}/fo{d:%d}{_mon(d)}{d:%Y}bhav.csv.zip", chk_old)
_BY_KEY = {s.key: s for s in download.SOURCES}
SAME_IN_BOTH_ERAS = ("delivery", "index_close", "participant_oi", "participant_vol", "fo_ban_list",
                     "combined_oi_mwpl")


def sources_for(d: dt.date) -> list:
    """Cash bhavcopy first (it decides holiday or session), then the rest."""
    if d < UDIFF_FROM:
        first = [OLD_CASH, OLD_FO] + ([_BY_KEY["cash_bhavcopy"], _BY_KEY["fo_bhavcopy"]] if d == PARITY_DAY else [])
    else:
        first = [_BY_KEY["cash_bhavcopy"], _BY_KEY["fo_bhavcopy"]]
    return first + [_BY_KEY[k] for k in SAME_IN_BOTH_ERAS]


def stable_id(*parts) -> int:
    """A deterministic 60-bit id for an old-format row (UDiFF carries NSE's own instrument id).
    Far above NSE's own ids, so the two can never collide."""
    key = "|".join("" if p is None else str(p) for p in parts)
    return (1 << 60) | int(hashlib.sha256(key.encode()).hexdigest()[:14], 16)


def _num(v):
    if v in (None, "", "-"):
        return None
    try:
        x = float(str(v).replace(",", ""))
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def old_cash_frame(rows: list[dict], d: dt.date) -> pd.DataFrame:
    out = []
    for r in rows:
        if not r.get("SYMBOL") or _old_date(r.get("TIMESTAMP", "")) != d:
            continue
        out.append({
            "trad_dt": d, "biz_dt": d, "sgmt": "CM", "src": "NSE", "fin_instrm_tp": "STK",
            "fin_instrm_id": stable_id("CM", r.get("ISIN") or r["SYMBOL"], r.get("SERIES")),
            "isin": r.get("ISIN") or None, "tckr_symb": r["SYMBOL"], "scty_srs": r.get("SERIES") or None,
            "opn_pric": _num(r.get("OPEN")), "hgh_pric": _num(r.get("HIGH")), "lw_pric": _num(r.get("LOW")),
            "cls_pric": _num(r.get("CLOSE")), "last_pric": _num(r.get("LAST")),
            "prvs_clsg_pric": _num(r.get("PREVCLOSE")), "ttl_tradg_vol": _num(r.get("TOTTRDQTY")),
            "ttl_trf_val": _num(r.get("TOTTRDVAL")), "ttl_nb_of_txs_exctd": _num(r.get("TOTALTRADES")),
            "rmks": "old-format bhavcopy"})
    return pd.DataFrame(out, columns=list(out[0]) if out else ["trad_dt"])


def old_fo_frame(rows: list[dict], d: dt.date) -> pd.DataFrame:
    out = []
    for r in rows:
        tp = OLD_FO_TYPES.get(r.get("INSTRUMENT", ""))
        if tp is None or _old_date(r.get("TIMESTAMP", "")) != d:
            continue                       # footer lines ("Updated ...") and unknown instruments
        expiry = _old_date(r.get("EXPIRY_DT", ""))
        option = r.get("OPTION_TYPE") or None
        option = None if option in ("XX", "FF") else option
        strike = _num(r.get("STRIKE_PR")) if option else None
        value = _num(r.get("VAL_INLAKH"))
        out.append({
            "trad_dt": d, "biz_dt": d, "sgmt": "FO", "src": "NSE", "fin_instrm_tp": tp,
            "fin_instrm_id": stable_id("FO", tp, r["SYMBOL"], expiry, strike, option),
            "tckr_symb": r["SYMBOL"], "xpry_dt": expiry, "strk_pric": strike, "optn_tp": option,
            "opn_pric": _num(r.get("OPEN")), "hgh_pric": _num(r.get("HIGH")), "lw_pric": _num(r.get("LOW")),
            "cls_pric": _num(r.get("CLOSE")), "sttlm_pric": _num(r.get("SETTLE_PR")),
            "opn_intrst": _num(r.get("OPEN_INT")), "chng_in_opn_intrst": _num(r.get("CHG_IN_OI")),
            "ttl_tradg_vol": _num(r.get("CONTRACTS")),
            "ttl_trf_val": None if value is None else value * 1e5,   # lakhs -> rupees
            "new_brd_lot_qty": None, "undrlyg_pric": None, "rmks": "old-format bhavcopy"})
    return pd.DataFrame(out, columns=list(out[0]) if out else ["trad_dt"])


def _old_name_date(name: str) -> dt.date:
    return dt.datetime.strptime(re.search(r"(\d{2}[A-Za-z]{3}\d{4})", name).group(1).title(), "%d%b%Y").date()


def _inside_date(rows: list[dict]) -> dt.date:
    """The one trade date written inside an old-format file (TIMESTAMP); raises if none or several."""
    dates = {_old_date(r.get("TIMESTAMP", "")) for r in rows if r.get("TIMESTAMP")} - {None}
    if len(dates) != 1:
        raise load_raw.LoadError(f"TIMESTAMP values inside the file: {sorted(dates)}")
    return dates.pop()


def read_old_cash(path: Path):
    rows = _old_rows(path.read_bytes())
    d = _inside_date(rows)
    return old_cash_frame(rows, d), d


def read_old_fo(path: Path):
    rows = _old_rows(path.read_bytes())
    d = _inside_date(rows)
    return old_fo_frame(rows, d), d


LOADERS = {
    "cash_bhavcopy_old": ("cash_bhavcopy_old", "cm*bhav.csv.zip", _old_name_date, read_old_cash,
                          "raw.cash_bhavcopy_1d"),
    "fo_bhavcopy_old": ("fo_bhavcopy_old", "fo*bhav.csv.zip", _old_name_date, read_old_fo, "raw.fo_bhavcopy_1d"),
    **{k: load_raw.SOURCES[k] for k in ("cash_bhavcopy", "fo_bhavcopy") + SAME_IN_BOTH_ERAS},
}


def parity(old: pd.DataFrame, new: pd.DataFrame, columns=("cls_pric", "prvs_clsg_pric")) -> dict:
    """Compare an old-format and a UDiFF frame of the same day: rows matched on symbol and series
    (cash) or symbol, type, expiry, strike and option (F&O). Returns counts and the worst gap."""
    keys = ["tckr_symb", "scty_srs"] if "scty_srs" in old.columns else \
        ["tckr_symb", "fin_instrm_tp", "xpry_dt", "strk_pric", "optn_tp"]
    a = old.set_index(keys)
    b = new.set_index(keys)
    common = a.index.intersection(b.index)
    worst = {}
    for c in columns:
        x = pd.to_numeric(a.loc[common, c], errors="coerce")
        y = pd.to_numeric(b.loc[common, c], errors="coerce")
        diff = (x - y).abs()
        worst[c] = float(diff.max()) if len(diff.dropna()) else None
    return {"matched": len(common), "only_old": len(a.index.difference(b.index)),
            "only_new": len(b.index.difference(a.index)), "worst_abs_difference": worst}


# ----------------------------------------------------------------------------- 1. download
def run_download(start: dt.date, end: dt.date, dry_run: bool = False) -> dict:
    cfg = S.settings()["nse"]
    pause = max(1.0, float(cfg.get("pause_between_files_seconds", 1.0)))
    today = S.today_ist()
    sessions = session_config()
    log, report = [], {"sessions": [], "holidays": [], "missing": []}
    previous = None
    for d in candidate_days(start, min(end, today - dt.timedelta(days=1)), sessions):
        srcs = sources_for(d)
        if dry_run:
            todo = [s.key for s in srcs if not download.have(download.target_for(s, d))]
            print(f"  {d} would fetch: {', '.join(todo) or 'nothing'}")
            continue
        cash = download.get_one(srcs[0], d, previous, cfg, log)
        if cash == "not_published":
            report["holidays"].append(d.isoformat())
            continue
        if cash not in ("ok", "already_had"):
            report["missing"].append({"date": d.isoformat(), "source": srcs[0].key, "status": cash})
            continue
        for src in srcs[1:]:
            status = download.get_one(src, d, previous, cfg, log)
            if status not in ("ok", "already_had"):
                report["missing"].append({"date": d.isoformat(), "source": src.key, "status": status})
            if status != "already_had":
                time.sleep(pause)
        report["sessions"].append(d.isoformat())
        previous = d
        if cash != "already_had":
            time.sleep(pause)
    if log:
        S.append_csv(S.ROOT / BACKFILL_LOG, download.LOG_HEADER, log)
    return report


# ----------------------------------------------------------------------------- 2. load
def connect(db: Path):
    import duckdb
    db.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db))
    con.execute(S.path("schema_sql").read_text(encoding="utf-8"))
    return con


def load_range(con, start: dt.date, end: dt.date, folder_root: Path | None = None) -> dict:
    """Import every downloaded file dated within [start, end] that is not loaded yet."""
    from . import receipts
    receipts.ensure(con, ("meta.file_load",))
    root = folder_root or S.path("source_daily")
    done = {r[0] for r in con.execute(
        "SELECT file_sha256 FROM meta.file_load WHERE status IN ('loaded','duplicate')").fetchall()}
    summary = {}
    for key, (folder, pattern, name_date, reader, table) in LOADERS.items():
        loaded = failed = already = 0
        for f in sorted((root / folder).rglob(pattern)):
            if f.name.endswith(".part"):
                continue
            try:
                nd = name_date(f.name)
            except (AttributeError, ValueError):
                continue
            if not start <= nd <= end:
                continue
            if key in ("cash_bhavcopy", "fo_bhavcopy") and nd < UDIFF_FROM:
                continue                   # the parity file is compared, not loaded twice
            h = load_raw.sha256(f)
            if h in done:
                already += 1
                continue
            load_id = con.execute("SELECT nextval('meta.load_id_seq')").fetchone()[0]
            try:
                df, d = reader(f)
                if d != nd:
                    raise load_raw.LoadError(f"date inside the file is {d}, the name says {nd}")
                con.execute("BEGIN")
                n, bad = load_raw.insert(con, table, df, load_id)
                if bad:
                    load_raw.check(con, load_id, d, None, "non_numeric_cells_to_null", "info", f"{bad} cells")
                load_raw.validate(con, key.replace("_old", ""), load_id, d)
                con.execute("INSERT INTO meta.file_load (load_id, source, file_name, file_path, file_sha256, "
                            "data_date, row_count, status, received_at) VALUES (?,?,?,?,?,?,?, 'loaded', ?)",
                            [load_id, key, f.name, str(f), h, d, n, receipts.file_received_at(f)])
                con.execute("COMMIT")
                done.add(h)
                loaded += 1
            except Exception as e:  # noqa: BLE001 - recorded, never silent
                try:
                    con.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                con.execute("INSERT INTO meta.file_load (load_id, source, file_name, file_path, file_sha256, "
                            "data_date, row_count, status, message, received_at) VALUES (?,?,?,?,?,?,0,'failed',?,?)",
                            [load_id, key, f.name, str(f), h, nd, str(e)[:500], receipts.file_received_at(f)])
                failed += 1
        summary[key] = {"loaded": loaded, "already": already, "failed": failed}
    return summary


# ----------------------------------------------------------------------------- 3. build
def mark_short_sessions(con, cfg: dict | None = None) -> dict:
    """Mark configured short sessions, then any session with market turnover below 30% of the median
    of the previous 20 analysis sessions. Both stay sessions (their move is folded forward) but leave
    every window."""
    cfg = cfg or session_config()
    listed = []
    for day, kind in sorted(cfg["short"].items()):
        n = con.execute("SELECT count(*) FROM ref.trading_day WHERE trade_date = ?", [day]).fetchone()[0]
        if n:
            con.execute("UPDATE ref.trading_day SET session_type = ?, use_in_analysis = FALSE WHERE trade_date = ?",
                        [kind, day])
            listed.append(day.isoformat())
    rows = con.execute("""
        SELECT t.trade_date, sum(e.turnover_rs) FROM ref.trading_day t
        JOIN clean.stock_eod_1d e ON e.trade_date = t.trade_date AND e.series = 'EQ'
        WHERE t.use_in_analysis GROUP BY 1 ORDER BY 1""").fetchall()
    flagged = []
    history = []
    for day, turnover in rows:
        if len(history) >= SHORT_LOOKBACK and turnover is not None:
            median = statistics.median(history[-SHORT_LOOKBACK:])
            if median > 0 and turnover < SHORT_TURNOVER_RATIO * median:
                flagged.append({"date": day.isoformat(), "turnover_vs_median": round(turnover / median, 3)})
                con.execute("UPDATE ref.trading_day SET session_type = 'short', use_in_analysis = FALSE "
                            "WHERE trade_date = ?", [day])
                continue                   # a short day does not enter the median either
        if turnover is not None:
            history.append(turnover)
    con.execute("""
        UPDATE ref.trading_day t SET day_seq = s.n
        FROM (SELECT trade_date, row_number() OVER (ORDER BY trade_date) AS n FROM ref.trading_day
              WHERE use_in_analysis) s WHERE s.trade_date = t.trade_date""")
    con.execute("UPDATE ref.trading_day SET day_seq = NULL WHERE NOT use_in_analysis")
    return {"listed": listed, "flagged_by_turnover": flagged}


def build(con) -> dict:
    from market_pulse.nse import build_clean
    build_clean.build_ref(con)
    build_clean.build_clean(con)
    return mark_short_sessions(con)


# ----------------------------------------------------------------------------- 4. coverage
def coverage(con, start: dt.date | None = None, end: dt.date | None = None) -> dict:
    """What the history holds, per session and in total. Every number is a count from the database."""
    start = start or dt.date.min
    end = end or dt.date.max
    days = con.execute("""
        SELECT trade_date, session_type, use_in_analysis FROM ref.trading_day
        WHERE trade_date BETWEEN ? AND ? ORDER BY 1""", [start, end]).fetchall()
    per = {d: {"kind": k, "analysis": u} for d, k, u in days}

    def count(sql):
        for d, n in con.execute(sql, [start, end]).fetchall():
            if d in per:
                yield d, n

    for d, n in count("SELECT trade_date, count(*) FROM clean.stock_eod_1d WHERE trade_date BETWEEN ? AND ? "
                      "AND series = 'EQ' GROUP BY 1"):
        per[d]["eq_stocks"] = n
    for d, n in count("SELECT trade_date, count(*) FROM clean.stock_eod_1d WHERE trade_date BETWEEN ? AND ? "
                      "AND series = 'EQ' AND delivery_qty IS NULL GROUP BY 1"):
        per[d]["eq_without_delivery"] = n
    for d, n in count("SELECT trade_date, count(*) FROM clean.index_eod_1d WHERE trade_date BETWEEN ? AND ? "
                      "AND index_name = 'Nifty 500' GROUP BY 1"):
        per[d]["nifty500"] = n
    for d, n in count("SELECT trade_date, count(DISTINCT underlying) FROM clean.futures_1d "
                      "WHERE trade_date BETWEEN ? AND ? AND underlying_type = 'stock' GROUP BY 1"):
        per[d]["stock_futures"] = n
    for d, n in count("SELECT trade_date, count(*) FROM clean.futures_1d WHERE trade_date BETWEEN ? AND ? "
                      "AND underlying_type = 'stock' AND lot_size IS NULL GROUP BY 1"):
        per[d]["futures_without_lot"] = n

    analysis = [d for d, v in per.items() if v["analysis"]]
    stocks = [per[d].get("eq_stocks", 0) for d in analysis]
    eq_total = sum(stocks)
    no_deliv = sum(per[d].get("eq_without_delivery", 0) for d in analysis)
    years = {}
    for d in analysis:
        years[d.year] = years.get(d.year, 0) + 1
    summary = {
        "first_session": min(per).isoformat() if per else None,
        "last_session": max(per).isoformat() if per else None,
        "analysis_sessions": len(analysis),
        "sessions_by_year": years,
        "short_sessions": [{"date": d.isoformat(), "kind": v["kind"]} for d, v in per.items() if not v["analysis"]],
        "eq_stocks_per_session": {"min": min(stocks) if stocks else 0,
                                  "median": statistics.median(stocks) if stocks else 0,
                                  "max": max(stocks) if stocks else 0},
        "eq_rows_without_delivery_pct": round(100 * no_deliv / eq_total, 2) if eq_total else None,
        "sessions_without_nifty500": [d.isoformat() for d in analysis if not per[d].get("nifty500")],
        "sessions_without_stock_futures": [d.isoformat() for d in analysis if not per[d].get("stock_futures")],
        "sessions_with_futures_lot_unknown": sum(1 for d in analysis if per[d].get("futures_without_lot")),
        "sessions_with_few_stocks": [d.isoformat() for d in analysis
                                     if stocks and per[d].get("eq_stocks", 0) < 0.9 * statistics.median(stocks)],
    }
    return {"summary": summary, "per_session": {d.isoformat(): v for d, v in per.items()}}


def coverage_text(report: dict) -> str:
    s = report["summary"]
    lines = [f"History {s['first_session']} to {s['last_session']}: {s['analysis_sessions']} analysis sessions.",
             "Sessions by year: " + ", ".join(f"{y} {n}" for y, n in sorted(s["sessions_by_year"].items())),
             f"Short sessions kept out of windows: {len(s['short_sessions'])}.",
             "EQ stocks per session: min {min}, median {median}, max {max}.".format(**s["eq_stocks_per_session"]),
             f"EQ rows without delivery: {s['eq_rows_without_delivery_pct']}%.",
             f"Sessions without a Nifty 500 close: {len(s['sessions_without_nifty500'])}.",
             f"Sessions without stock futures: {len(s['sessions_without_stock_futures'])}.",
             f"Sessions where futures lot size is unknown (old format): {s['sessions_with_futures_lot_unknown']}.",
             f"Sessions with fewer than 90% of the usual stocks: {len(s['sessions_with_few_stocks'])}."]
    return "\n".join(lines)


def write_report(name: str, report: dict) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / name
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return path


# ----------------------------------------------------------------------------- command line
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backfill NSE history for the rulebook (run on a PC that reaches NSE)")
    ap.add_argument("command", choices=("download", "load", "build", "coverage", "all"))
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default=None, help="default: yesterday")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    start = dt.date.fromisoformat(a.start)
    end = dt.date.fromisoformat(a.end) if a.end else S.today_ist() - dt.timedelta(days=1)
    if a.command in ("download", "all"):
        report = run_download(start, end, a.dry_run)
        if not a.dry_run:
            print(f"download: {len(report['sessions'])} sessions, {len(report['holidays'])} holidays, "
                  f"{len(report['missing'])} files missing")
            write_report("backfill_download.json", report)
        if a.dry_run or a.command == "download":
            return 0 if a.dry_run or not report["missing"] else 2
    con = connect(Path(a.db))
    if a.command in ("load", "all"):
        print("load:", json.dumps(load_range(con, start, end)))
    if a.command in ("build", "all"):
        marked = build(con)
        print(f"build: {len(marked['listed'])} listed short sessions, "
              f"{len(marked['flagged_by_turnover'])} flagged by turnover {marked['flagged_by_turnover']}")
    if a.command in ("coverage", "all", "build"):
        report = coverage(con, start, end)
        path = write_report("coverage.json", report)
        print(coverage_text(report))
        print(f"Full report: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
