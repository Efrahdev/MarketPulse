"""Paths and logging for the local NSE nightly workflow."""
from __future__ import annotations

import csv
from contextvars import ContextVar
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[3]
SETTINGS_FILE = ROOT / "config" / "nse_pipeline.json"
progress_sink = ContextVar("nse_progress_sink", default=None)


def progress(message, *, flush=True):
    print(message, flush=flush)
    if sink := progress_sink.get():
        sink(message)


def settings() -> dict:
    return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))


def path(key: str) -> Path:
    return ROOT / settings()["paths"][key]


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def today_ist() -> dt.date:
    return now_ist().date()


def append_csv(log_path: Path, header: list[str], rows: list[list]) -> None:
    """Append rows to a log. Never rewrites or deletes it; writes the header only for a new file."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new = not log_path.exists() or log_path.stat().st_size == 0
    with open(log_path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(header)
        w.writerows(rows)


def log_pipeline(step: str, status: str, detail: str = "") -> None:
    append_csv(path("pipeline_log"), ["at_ist", "step", "status", "detail"],
               [[now_ist().strftime("%Y-%m-%d %H:%M:%S"), step, status, detail]])


def write_json(target: Path, value):
    pending = target.with_suffix(target.suffix + ".part")
    pending.write_text(json.dumps(value, indent=1, allow_nan=False), encoding="utf-8")
    pending.replace(target)
