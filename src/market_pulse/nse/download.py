"""Download the NSE end-of-day files, following 5_scripts/eod_download/SKILL.md exactly.

    py -I 5_scripts\\eod_download\\download_eod.py                 catch up from the last complete day to today
    py -I 5_scripts\\eod_download\\download_eod.py --date 2026-11-27   one day only
    py -I 5_scripts\\eod_download\\download_eod.py --final-pass        the last pass of the night: a day with no
                                                                       cash file is logged as a holiday
    py -I 5_scripts\\eod_download\\download_eod.py --dry-run           show what it would fetch, fetch nothing

Golden rules (SKILL.md): never overwrite; save as .part, check, then rename; check content and the date INSIDE
the file; writes only to 1_source_data; one append-only log row per attempt.
The exit code is 0 when every expected file is present, 2 when something is still missing.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import settings as S

LOG_HEADER = ["source", "date", "url", "status", "bytes"]


# ----------------------------------------------------------------------------- date checks inside each file
class CheckFailed(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _text(body: bytes) -> str:
    return body.decode("utf-8-sig", errors="replace")


def _csv_guard(body: bytes) -> None:
    if not body or not body.strip():
        raise CheckFailed("bad_content", "empty file")
    if body.lstrip()[:1] == b"<":
        raise CheckFailed("not_published", "an HTML page, not a data file")


def _zip_first_member(body: bytes, want_name: str | None = None) -> str:
    if body[:2] != b"PK":
        if body.lstrip()[:1] == b"<":
            raise CheckFailed("not_published", "an HTML page, not a zip")
        raise CheckFailed("bad_content", "not a zip file")
    z = zipfile.ZipFile(io.BytesIO(body))
    names = z.namelist()
    member = want_name if want_name in names else next((n for n in names if n.lower().endswith(".csv")), None)
    if want_name and want_name not in names:
        raise CheckFailed("bad_content", f"zip does not hold {want_name}: {names}")
    if not member:
        raise CheckFailed("bad_content", f"no CSV inside the zip: {names}")
    return _text(z.read(member))


def _first_data_row(text: str) -> list[str]:
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) < 2:
        raise CheckFailed("bad_content", "no data rows")
    return [c.strip() for c in rows[1]]


def _expect(found: str, want: str, what: str) -> None:
    if found.strip().upper() != want.strip().upper():
        raise CheckFailed("wrong_date", f"{what} is {found!r}, expected {want!r}")


def chk_udiff(body, d, p):  # cash and F&O bhavcopy: TradDt YYYY-MM-DD
    _expect(_first_data_row(_zip_first_member(body))[0], f"{d:%Y-%m-%d}", "TradDt")


def chk_delivery(body, d, p):  # DATE1 DD-Mon-YYYY (the 24 Nov trap: a copy of the day before)
    _csv_guard(body)
    _expect(_first_data_row(_text(body))[2], f"{d:%d-%b-%Y}", "DATE1")


def chk_index(body, d, p):  # Index Date DD-MM-YYYY
    _csv_guard(body)
    _expect(_first_data_row(_text(body))[1], f"{d:%d-%m-%Y}", "Index Date")


def chk_mwpl(body, d, p):  # zip holding combineoi_DDMMYYYY.csv, Date DD-MON-YYYY
    text = _zip_first_member(body, f"combineoi_{d:%d%m%Y}.csv")
    _expect(_first_data_row(text)[0], f"{d:%d-%b-%Y}", "Date")


def chk_ban(body, d, p):  # first line "Securities in Ban For Trade Date DD-MMM-YYYY:"
    _csv_guard(body)
    first = _text(body).splitlines()[0]
    m = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", first)
    if not m:
        raise CheckFailed("bad_content", f"no date in the first line: {first!r}")
    _expect(m.group(1), f"{d:%d-%b-%Y}", "ban trade date")


def chk_participant(body, d, p):  # title "as on Mon DD, YYYY"
    _csv_guard(body)
    first = _text(body).splitlines()[0]
    m = re.search(r"as on ([A-Za-z]{3}) (\d{1,2}), (\d{4})", first)
    if not m:
        raise CheckFailed("bad_content", f"no 'as on' date in the title: {first[:90]!r}")
    found = dt.datetime.strptime(" ".join(m.groups()), "%b %d %Y").date()
    if found != d:
        raise CheckFailed("wrong_date", f"title date is {found}, expected {d}")


def chk_fii(body, d, p):  # binary Excel; title cell "FII DERIVATIVES STATISTICS FOR DD-Mon-YYYY"
    if body[:4] != b"\xd0\xcf\x11\xe0":
        if body.lstrip()[:1] == b"<":
            raise CheckFailed("not_published", "an HTML page, not an Excel file")
        raise CheckFailed("bad_content", "not an old-style Excel file")
    try:
        import xlrd  # optional: if it is missing we trust the file name, as SKILL.md allows
    except ImportError:
        return
    title = str(xlrd.open_workbook(file_contents=body).sheet_by_index(0).cell_value(0, 0))
    m = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", title)
    if m:
        _expect(m.group(1), f"{d:%d-%b-%Y}", "title date")


def chk_short(body, d, p):  # the file of day D lists trades of the PREVIOUS trading day P
    _csv_guard(body)
    rows = list(csv.DictReader(io.StringIO(_text(body))))
    dates = {r.get("Trade Date", "").strip().upper() for r in rows if r.get("Trade Date")}
    if not rows:
        return  # a valid file with no short sales at all
    if p is None:
        raise CheckFailed("wrong_date", f"previous trading day unknown; file holds {sorted(dates)}")
    want = f"{p:%d-%b-%Y}".upper()
    if dates != {want}:
        raise CheckFailed("wrong_date", f"Trade Date values {sorted(dates)}, expected only {want}")


# ----------------------------------------------------------------------------- the ten sources (SKILL.md table)
@dataclass
class Source:
    key: str
    folder: str
    url_path: Callable[[dt.date], str]
    check: Callable


SOURCES = [
    Source("cash_bhavcopy", "cash_bhavcopy", lambda d: f"/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", chk_udiff),
    Source("delivery", "delivery", lambda d: f"/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv", chk_delivery),
    Source("fo_bhavcopy", "fo_bhavcopy", lambda d: f"/content/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", chk_udiff),
    Source("index_close", "index_close", lambda d: f"/content/indices/ind_close_all_{d:%d%m%Y}.csv", chk_index),
    Source("combined_oi_mwpl", "combined_oi_mwpl", lambda d: f"/archives/nsccl/mwpl/combineoi_{d:%d%m%Y}.zip", chk_mwpl),
    Source("fo_ban_list", "fo_ban_list", lambda d: f"/archives/fo/sec_ban/fo_secban_{d:%d%m%Y}.csv", chk_ban),
    Source("participant_oi", "participant_oi", lambda d: f"/content/nsccl/fao_participant_oi_{d:%d%m%Y}.csv", chk_participant),
    Source("participant_vol", "participant_vol", lambda d: f"/content/nsccl/fao_participant_vol_{d:%d%m%Y}.csv", chk_participant),
    Source("fii_derivative_stats", "fii_derivative_stats", lambda d: f"/content/fo/fii_stats_{d:%d-%b-%Y}.xls", chk_fii),
    Source("short_selling", "short_selling", lambda d: f"/archives/equities/shortSelling/shortselling_{d:%d%m%Y}.csv", chk_short),
]


def target_for(src: Source, d: dt.date) -> Path:
    name = src.url_path(d).rsplit("/", 1)[1]
    return S.path("source_daily") / src.folder / f"{d:%Y-%m}" / name


def have(p: Path) -> bool:
    return p.exists() and p.stat().st_size > 0


def cash_days_on_disk() -> list[dt.date]:
    out = []
    for f in (S.path("source_daily") / "cash_bhavcopy").rglob("BhavCopy_NSE_CM_0_0_0_*_F_0000.csv.zip"):
        m = re.search(r"_(\d{8})_F_", f.name)
        if m:
            out.append(dt.datetime.strptime(m.group(1), "%Y%m%d").date())
    return sorted(out)


def previous_trading_day(d: dt.date) -> dt.date | None:
    earlier = [x for x in cash_days_on_disk() if x < d]
    return earlier[-1] if earlier else None


def logged_holidays() -> set[dt.date]:
    log = S.path("download_log")
    out = set()
    if log.exists():
        with open(log, newline="", encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                if r.get("status") == "holiday":
                    try:
                        out.add(dt.date.fromisoformat(r["date"]))
                    except ValueError:
                        pass
    return out


def day_complete(d: dt.date) -> bool:
    return all(have(target_for(s, d)) for s in SOURCES)


def days_to_process(cfg_start: dt.date, today: dt.date) -> list[dt.date]:
    """Every incomplete weekday within the configured history, oldest first."""
    hol = logged_holidays()
    out, d = [], cfg_start
    while d <= today:
        if d.weekday() < 5 and d not in hol and not day_complete(d):
            out.append(d)
        d += dt.timedelta(days=1)
    return out


# ----------------------------------------------------------------------------- fetching
def fetch(url: str, cfg: dict) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": cfg["user_agent"], "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=cfg["timeout_seconds"]) as r:
        return r.status, r.read()


def get_one(src: Source, d: dt.date, p: dt.date | None, cfg: dict, log: list) -> str:
    url = cfg["server"] + src.url_path(d)
    target = target_for(src, d)
    if have(target):
        log.append([src.key, d.isoformat(), url, "already_had", target.stat().st_size])
        return "already_had"
    status, detail, size = "", "", 0
    waits = list(cfg["retry_waits_seconds"])
    for attempt in range(len(waits) + 1):
        try:
            code, body = fetch(url, cfg)
            if code != 200:
                status = f"http_{code}"
                break
            src.check(body, d, p)
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(target.name + ".part")
            part.write_bytes(body)
            if have(target):  # appeared meanwhile: never overwrite
                part.unlink()
                status, size = "already_had", target.stat().st_size
            else:
                part.rename(target)  # rename fails rather than overwrite on Windows
                status, size = "ok", len(body)
            break
        except CheckFailed as e:
            status, detail = e.status, e.detail
            break  # wrong content or date: no retry in this pass
        except urllib.error.HTTPError as e:
            status = "not_published" if e.code == 404 else f"http_{e.code}"
            if e.code < 500:
                break
        except Exception as e:  # network error or timeout: retry with back-off
            status = f"error_{type(e).__name__}"
        if attempt < len(waits):
            time.sleep(waits[attempt])
    log.append([src.key, d.isoformat(), url, status, size])
    if detail:
        S.progress(f"    {src.key} {d}: {status} ({detail})")
    return status


def run(days: list[dt.date], final_pass: bool, dry_run: bool) -> dict:
    cfg = S.settings()["nse"]
    today = S.today_ist()
    log: list = []
    summary = {s.key: {"ok": 0, "already_had": 0, "missing": 0} for s in SOURCES}
    # "pending": today's reports that NSE has not published yet (it publishes them in the evening). They are
    # also in "missing" (the command line still exits 2), but they do not stop the nightly workflow from
    # importing the earlier days already on disk (pipeline.py).
    report = {"days": [], "missing": [], "holidays": [], "pending": []}
    for d in days:
        if dry_run:
            todo = [s.key for s in SOURCES if not have(target_for(s, d))]
            print(f"  {d} would fetch: {', '.join(todo) or 'nothing'}")
            continue
        p = previous_trading_day(d)
        cash = get_one(SOURCES[0], d, p, cfg, log)
        if cash not in ("ok", "already_had"):
            if cash == "not_published" and (d < today or final_pass):
                log.append(["cash_bhavcopy", d.isoformat(), "", "holiday", 0])
                report["holidays"].append(d.isoformat())
                S.progress(f"  {d}: no cash bhavcopy -> holiday, rest of the day skipped")
            else:
                row = {"date": d.isoformat(), "source": "cash_bhavcopy", "status": cash}
                report["missing"].append(row)
                if cash == "not_published" and d == today and not final_pass:
                    report["pending"].append(row)
                    S.progress(f"  {d}: today's reports are not published yet; earlier days are imported now")
                else:
                    S.progress(f"  {d}: cash bhavcopy {cash}; will try again on the next pass")
            continue
        summary["cash_bhavcopy"]["ok" if cash == "ok" else "already_had"] += 1
        p = previous_trading_day(d)
        for src in SOURCES[1:]:
            st = get_one(src, d, p, cfg, log)
            key = st if st in ("ok", "already_had") else "missing"
            summary[src.key][key] += 1
            if key == "missing":
                row = {"date": d.isoformat(), "source": src.key, "status": st}
                report["missing"].append(row)
                if st == "not_published" and d == today and not final_pass:
                    report["pending"].append(row)  # NSE publishes the F&O files after the cash ones
                if final_pass:
                    log.append([src.key, d.isoformat(), "", "missing", 0])
            if st != "already_had":
                time.sleep(cfg["pause_between_files_seconds"])
        report["days"].append(d.isoformat())
    if log:
        S.append_csv(S.path("download_log"), LOG_HEADER, log)
    for k, v in summary.items():
        S.progress(f"  {k:22s} downloaded {v['ok']:3d}  already had {v['already_had']:3d}  missing {v['missing']:3d}")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Download NSE end-of-day files (SKILL.md)")
    ap.add_argument("--date", help="one trade date, YYYY-MM-DD")
    ap.add_argument("--final-pass", action="store_true", help="last pass of the night: no cash file means holiday")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", help="also write the run report to this file")
    a = ap.parse_args(argv)
    start = dt.date.fromisoformat(S.settings()["history_start"])
    days = [dt.date.fromisoformat(a.date)] if a.date else days_to_process(start, S.today_ist())
    print(f"NSE EOD download: {len(days)} day(s) to check" + (f", {days[0]} to {days[-1]}" if days else ""))
    report = run(days, a.final_pass, a.dry_run)
    S.log_pipeline("download_eod", "missing" if report["missing"] else "ok",
                   f"days={len(days)} missing={len(report['missing'])} holidays={report['holidays']}")
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["missing"]:
        print("STILL MISSING:")
        for m in report["missing"]:
            print(f"  {m['date']} {m['source']} ({m['status']})")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
