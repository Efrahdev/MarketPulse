"""Small readers for the status files the parts of the app leave in runtime/ (no database, stdlib only)."""
import csv
import json

from .instance import ROOT

COLLECTOR_STATUS = ROOT / "runtime" / "collector_status.json"
HISTORY_STATUS = ROOT / "runtime" / "history_status.json"
NIGHTLY_STATUS = ROOT / "runtime" / "nse" / "nightly_status.json"
PIPELINE_LOG = ROOT / "runtime" / "nse_pipeline_log.csv"
EXIT_FILE = ROOT / "runtime" / "session_exit.json"


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def last_pipeline_runs(path=PIPELINE_LOG):
    """The newest 'nightly' row of the NSE pipeline log, and the newest one that finished cleanly."""
    last = last_ok = None
    try:
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row.get("step") == "nightly":
                    last = row
                    if row.get("status") == "ok":
                        last_ok = row
    except OSError:
        pass
    return {"last": last, "last_ok": last_ok}


def tail(path, lines=40, max_bytes=65536):
    """The last lines of a text file (read from the end; never the whole file)."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return [line.rstrip("\r") for line in data.split("\n") if line.strip()][-lines:]
