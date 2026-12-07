"""Nightly recovery copy of the operating DuckDB database, taken after a CHECKPOINT."""
from contextlib import nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import time

import duckdb

ROOT = Path(__file__).resolve().parents[3]
POLICY = ROOT / "config" / "storage_policy.json"
PREFIX = "market_pulse_"


def settings():
    try:
        policy = json.loads(POLICY.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        policy = {}
    nightly = policy.get("nightly_backup", {})
    folder = Path(nightly.get("folder", "data/backups"))
    return {"enabled": nightly.get("enabled", True),
            "folder": folder if folder.is_absolute() else ROOT / folder,
            "keep": max(1, int(nightly.get("keep", policy.get("local_recovery_snapshots_proposed", 2))))}


def database_path(db):
    path = db.execute("SELECT path FROM duckdb_databases() WHERE database_name=current_database()").fetchone()[0]
    return Path(path) if path else None


def bar_count(conn):
    try:
        return conn.execute("SELECT count(*) FROM market.bars_1m").fetchone()[0]
    except duckdb.Error:
        return None


def nightly_backup(db, day, *, lock=None, busy=lambda: False, config=None, log=print):
    """Copy the database once per trading day. Returns the backup path, or None when skipped.

    The caller passes the pipeline lock so no NSE import or delivery upload writes during the copy.
    """
    config = config or settings()
    if not config["enabled"]:
        return None
    source = database_path(db)
    if source is None:
        return None
    folder = config["folder"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{day:%Y%m%d}.duckdb"
    if target.exists():
        return target
    partial = target.with_name(target.name + ".partial")
    partial.unlink(missing_ok=True)
    with lock or nullcontext():
        if busy():
            log("Nightly backup postponed: the NSE workflow is running. It will run when the session closes.")
            return None
        started = time.monotonic()
        db.execute("CHECKPOINT")
        expected = bar_count(db)
        method = "file copy after CHECKPOINT"
        try:
            shutil.copyfile(source, partial)
        except OSError:
            # Windows may refuse to read a file DuckDB holds open; copy through DuckDB instead.
            partial.unlink(missing_ok=True)
            method = "COPY FROM DATABASE"
            current = db.execute("SELECT current_database()").fetchone()[0]
            db.execute(f"ATTACH '{partial.as_posix()}' AS nightly_backup_copy")
            try:
                db.execute(f'COPY FROM DATABASE "{current}" TO nightly_backup_copy')
            finally:
                db.execute("DETACH nightly_backup_copy")
    try:
        with duckdb.connect(str(partial), read_only=True) as check:
            copied = bar_count(check)
    except duckdb.Error as exc:
        partial.unlink(missing_ok=True)
        log(f"Nightly backup failed verification ({type(exc).__name__}). The previous backups were kept.")
        return None
    if expected is not None and copied != expected:
        partial.unlink(missing_ok=True)
        log(f"Nightly backup failed verification: {copied} candle rows copied, {expected} expected. "
            "The previous backups were kept.")
        return None
    os.replace(partial, target)
    manifest = {"day": day.isoformat(), "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source": str(source), "method": method, "bytes": target.stat().st_size,
                "candle_rows": copied, "seconds": round(time.monotonic() - started, 1)}
    target.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    for old in sorted(folder.glob(PREFIX + "*.duckdb"))[:-config["keep"]]:
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)
    log(f"Nightly backup saved to {target} ({manifest['bytes'] / 1e9:.2f} GB, {manifest['seconds']} s).")
    return target
