"""Read-only signals API for the dashboard (build plan step 26). Every reply is read from files the nightly run
published under runtime/rulebook/; no reply opens a database, runs a kernel or changes a file.

Published layout (written by `publish()` and the research CLIs):
    signals/YYYY-MM-DD.json        one evening: {"session", "published_at", "sha256", "body"}; body is the
                                   frozen order-sheet payload plus labels (live/order_sheet.payload)
    challengers/challengers_*.json the challenger books and promotion report (challengers/books.py)
    matched/matched_*.json         matched comparisons (challengers/matched.py)
    replay/replay_*.json           the walk-forward replay (replay.py)
    paper/paper_*.json             the challenger books and promotion over the paper era (nightly.py)
    nightly.json                   the last nightly attempt and the last success (nightly.py)

An evening file is written once: publishing a different body for a session already published is refused, the
same rule as the frozen record in the database. Every read rehashes the body and reports `verified`, so an
edited file shows as unverified instead of being served as the frozen decision.

Routes (GET):
    /api/signals/status                 what is published, how old, whether the latest evening verifies, and the
                                        last nightly attempt (stale when it failed or is newer than the evening)
    /api/signals/latest                 the newest evening
    /api/signals/evening?date=YYYY-MM-DD
    /api/signals/evenings               the published sessions, newest first
    /api/signals/stock?id=SECURITY_ID   one stock across the published evenings (rank, lane, labels, orders)
    /api/signals/challengers | matched | replay | paper   the newest report of that kind
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
from pathlib import Path
from threading import Lock

from .hashing import canonical_json, sha256_hex

SIGNALS = "signals"
REPORTS = {"challengers": "challengers_*.json", "matched": "matched_*.json", "replay": "replay_*.json",
           "paper": "paper_*.json"}
NIGHTLY = "nightly.json"
EVENING = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")
STOCK_EVENINGS = 120        # how far back /stock looks


def _clean(x):
    """NaN and infinities (written by the research CLIs) become null, so every reply is strict JSON."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


def dumps(payload) -> bytes:
    return json.dumps(_clean(payload), default=str, allow_nan=False, separators=(",", ":")).encode()


class AlreadyPublished(Exception):
    """A different body is already published for this session."""


def publish(root, session: dt.date, body: dict, at: dt.datetime | None = None) -> Path:
    """Write one evening atomically. The same body again is a no-op; a different body is refused."""
    folder = Path(root) / SIGNALS
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session.isoformat()}.json"
    plain = json.loads(canonical_json(body))
    digest = sha256_hex(plain)
    if path.exists():
        old = json.loads(path.read_text())
        if old.get("sha256") == digest:
            return path
        raise AlreadyPublished(f"{session}: a different evening is already published")
    at = at or dt.datetime.now(dt.timezone.utc)
    record = {"session": session.isoformat(), "published_at": at.isoformat(), "sha256": digest, "body": plain}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, allow_nan=False, separators=(",", ":")))
    os.replace(tmp, path)
    return path


class Store:
    """Reads published files, cached by modification time and size (a changed file is read again)."""

    def __init__(self, root):
        self.root = Path(root)
        self._cache = {}
        self._lock = Lock()

    def _read(self, path: Path):
        try:
            st = path.stat()
        except FileNotFoundError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        with self._lock:
            hit = self._cache.get(path)
            if hit and hit[0] == key:
                return hit[1]
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        with self._lock:
            self._cache[path] = (key, data)
        return data

    def sessions(self) -> list:
        folder = self.root / SIGNALS
        if not folder.is_dir():
            return []
        out = []
        for p in folder.iterdir():
            m = EVENING.match(p.name)
            if m:
                try:
                    out.append(dt.date.fromisoformat(m.group(1)))
                except ValueError:
                    continue
        return sorted(out, reverse=True)

    def evening(self, session: dt.date):
        rec = self._read(self.root / SIGNALS / f"{session.isoformat()}.json")
        if rec is None:
            return None
        body = rec.get("body")
        verified = body is not None and sha256_hex(body) == rec.get("sha256")
        return {**rec, "verified": verified}

    def nightly(self):
        return self._read(self.root / NIGHTLY)

    def report(self, kind: str):
        folder = self.root / kind
        if not folder.is_dir():
            return None, None
        files = sorted(folder.glob(REPORTS[kind]))
        if not files:
            return None, None
        return files[-1].name, self._read(files[-1])


def _date(args, key="date"):
    v = (args.get(key) or [None])[0]
    if v is None:
        raise ValueError(f"Use {key}=YYYY-MM-DD.")
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"Use {key}=YYYY-MM-DD.") from None


def _stock_line(rec, sid):
    body = rec["body"]
    row = next((r for r in body.get("ranked", []) if r.get("security_id") == sid), None)
    orders = [o for o in body.get("orders", []) if o.get("security_id") == sid]
    watch = [w for w in body.get("watch", []) if isinstance(w, dict) and w.get("security_id") == sid]
    if row is None and not orders and not watch:
        return None
    return {"session": rec["session"], "verified": rec["verified"], "ranked": row, "orders": orders, "watch": watch}


def handle(path: str, args: dict, store: Store, today: dt.date | None = None):
    """(status code, JSON bytes) for one GET."""
    today = today or dt.date.today()
    name = path[len("/api/signals/"):].strip("/")
    try:
        if name == "status":
            sessions = store.sessions()
            latest = store.evening(sessions[0]) if sessions else None
            reports = {}
            for kind in REPORTS:
                file, data = store.report(kind)
                reports[kind] = file
            night = store.nightly() or {}
            attempt = night.get("last_attempt") or {}
            stale = None
            if attempt:
                newer = attempt.get("session") and (not sessions or attempt["session"] > sessions[0].isoformat())
                stale = attempt.get("status") == "failed" or bool(newer)
            return 200, dumps({
                "nightly": {"status": attempt.get("status"), "session": attempt.get("session"),
                            "at": attempt.get("at"), "message": attempt.get("message"),
                            "seconds": attempt.get("seconds"), "over_budget": attempt.get("over_budget"),
                            "restated": attempt.get("restated") or []} if attempt else None,
                "stale": stale,
                "published": len(sessions), "latest": None if not sessions else sessions[0].isoformat(),
                "days_old": None if not sessions else (today - sessions[0]).days,
                "latest_verified": None if latest is None else latest["verified"],
                "latest_published_at": None if latest is None else latest.get("published_at"),
                "reports": reports, "paper_only": True,
            })
        if name == "evenings":
            return 200, dumps({"sessions": [d.isoformat() for d in store.sessions()]})
        if name in ("latest", "evening"):
            if name == "latest":
                sessions = store.sessions()
                if not sessions:
                    return 404, dumps({"error": "No evening has been published yet. The nightly run publishes one "
                                                "after the end-of-day data is in."})
                day = sessions[0]
            else:
                day = _date(args)
            rec = store.evening(day)
            if rec is None:
                return 404, dumps({"error": f"No evening published for {day.isoformat()}."})
            return 200, dumps(rec)
        if name == "stock":
            sid = (args.get("id") or [None])[0]
            if not sid:
                raise ValueError("Use id=SECURITY_ID.")
            lines = []
            for day in store.sessions()[:STOCK_EVENINGS]:
                rec = store.evening(day)
                if rec is not None and rec.get("body") is not None:
                    line = _stock_line(rec, sid)
                    if line is not None:
                        lines.append(line)
            return 200, dumps({"security_id": sid, "evenings": lines})
        if name in REPORTS:
            file, data = store.report(name)
            if data is None:
                return 404, dumps({"error": f"No {name} report yet. It is written by its command on the PC."})
            return 200, dumps({"file": file, "report": data})
    except ValueError as exc:
        return 400, dumps({"error": str(exc)})
    return 404, dumps({"error": "Page not found."})
