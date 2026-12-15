"""Research and checks read the verified nightly backup, read-only, never the live database (tracker item 24).

The live file (data/database/market_pulse.duckdb) belongs to the session: DuckDB lets one process open it, so a
script that opens it either fails while the app runs or, worse, blocks the app from starting. A nightly backup
(storage/backup.py) is a verified, immutable copy of the same data. Every research or check script opens its
database through `connect`, which:

- with no path, picks the newest backup whose manifest says it was verified (candle rows counted after the copy);
- refuses the live operating file, whatever the path is spelled like;
- opens read-only, so nothing a script does can change the copy it reads.
"""
from __future__ import annotations

import json
from pathlib import Path

from market_pulse.storage import backup

LIVE = backup.ROOT / "data" / "database" / "market_pulse.duckdb"


class LiveDatabase(ValueError):
    """The path names the app's operating database."""


def is_live(path: Path) -> bool:
    """True for the operating database, by resolved path or by its fixed name and folder."""
    p = Path(path)
    try:
        if p.resolve() == LIVE.resolve():
            return True
    except OSError:
        pass
    return p.name.lower() == LIVE.name and p.parent.name.lower() == LIVE.parent.name


def verified_backups(folder: Path | None = None) -> list[tuple[Path, dict]]:
    """(path, manifest) of every verified backup, newest day first. A copy without a readable manifest, or whose
    manifest has no candle count, was not verified and is skipped."""
    folder = folder or backup.settings()["folder"]
    out = []
    for f in Path(folder).glob(backup.PREFIX + "*.duckdb"):
        try:
            manifest = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest.get("candle_rows"), int) and manifest.get("day"):
            out.append((f, manifest))
    return sorted(out, key=lambda x: (x[1]["day"], x[0].name), reverse=True)


def latest_backup(folder: Path | None = None) -> Path:
    found = verified_backups(folder)
    if not found:
        raise FileNotFoundError(f"No verified nightly backup in {folder or backup.settings()['folder']}. "
                                "It is written after the market closes (storage/backup.py).")
    return found[0][0]


def resolve(path: Path | str | None = None, folder: Path | None = None) -> Path:
    """The database a research script may read: `path` if it is not the live file, else the newest backup."""
    if path is None:
        return latest_backup(folder)
    p = Path(path)
    if is_live(p):
        raise LiveDatabase(f"{p} is the app's live database. Research reads a nightly backup: leave --db out for "
                           "the newest verified copy, or pass a backup or a copy.")
    return p


def connect(path: Path | str | None = None, folder: Path | None = None):
    """A read-only connection to `resolve(path)`. duckdb is imported here, at call time, so a check's test can
    stand a fake module in for it."""
    import duckdb
    return duckdb.connect(str(resolve(path, folder)), read_only=True)
