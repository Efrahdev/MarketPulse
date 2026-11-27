"""SQLite store: schema, connection, config, metric registry and the instrument reference table.

Storage is "long" (one row per scan x symbol x metric), so a new screener column never
needs a schema change. A blank cell is stored as value NULL with its raw text, so it can
never be mistaken for a real zero.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from pathlib import Path

from .util import norm_header, norm_symbol, now_ist

ROOT = Path(__file__).resolve().parent.parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- Metric registry: one row per screener column the app knows about.
CREATE TABLE IF NOT EXISTS metric (
  key         TEXT PRIMARY KEY,
  label       TEXT NOT NULL,
  kind        TEXT NOT NULL,            -- pct | rvol | avg | count | flag | number | text
  aliases     TEXT NOT NULL,            -- JSON list of normalised headers
  description TEXT,
  sort_order  INTEGER NOT NULL DEFAULT 1000,
  builtin     INTEGER NOT NULL DEFAULT 0,
  first_seen  TEXT
);

-- Reference table: sector map + overrides + automatic classes for symbols seen in pastes.
CREATE TABLE IF NOT EXISTS instrument (
  symbol     TEXT PRIMARY KEY,          -- as TradingView shows it (M&M, BAJAJ_AUTO, NIFTY1!)
  nse_symbol TEXT,
  company    TEXT,
  sector     TEXT NOT NULL,
  industry   TEXT NOT NULL,
  klass      TEXT NOT NULL,             -- stock | unmapped | index | future
  source     TEXT NOT NULL              -- map | override | auto
);

-- One row per ingested screener scan.
CREATE TABLE IF NOT EXISTS snapshot (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  dataset       TEXT NOT NULL DEFAULT 'live',
  trade_date    TEXT NOT NULL,          -- YYYY-MM-DD
  capture_time  TEXT NOT NULL,          -- HH:MM IST
  timeframe_min INTEGER NOT NULL,
  candles       INTEGER NOT NULL,       -- completed candles 09:15 -> capture time
  source        TEXT,
  raw_text      TEXT NOT NULL,          -- the paste exactly as received (for reprocessing)
  row_count     INTEGER NOT NULL,
  warnings      TEXT NOT NULL DEFAULT '[]',
  ingested_at   TEXT NOT NULL,
  UNIQUE (dataset, trade_date, capture_time)
);

CREATE TABLE IF NOT EXISTS snapshot_row (
  snapshot_id INTEGER NOT NULL REFERENCES snapshot(id) ON DELETE CASCADE,
  symbol      TEXT NOT NULL,
  description TEXT,
  row_no      INTEGER NOT NULL,
  PRIMARY KEY (snapshot_id, symbol)
);

CREATE TABLE IF NOT EXISTS observation (
  snapshot_id INTEGER NOT NULL REFERENCES snapshot(id) ON DELETE CASCADE,
  symbol      TEXT NOT NULL,
  metric      TEXT NOT NULL REFERENCES metric(key),
  value       REAL,                     -- NULL = blank or unreadable cell, never 0
  raw         TEXT,                     -- the cell text as pasted
  PRIMARY KEY (snapshot_id, symbol, metric)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS ix_snapshot_day ON snapshot(dataset, trade_date, capture_time);

-- Handy for ad-hoc SQL or Excel: every value with its scan and sector.
CREATE VIEW IF NOT EXISTS v_observation AS
SELECT s.dataset, s.trade_date, s.capture_time, s.timeframe_min, s.candles,
       o.symbol, COALESCE(i.klass, 'unmapped') AS klass,
       COALESCE(i.sector, 'Unmapped') AS sector, COALESCE(i.industry, 'Unmapped') AS industry,
       o.metric, o.value, o.raw
FROM observation o
JOIN snapshot s ON s.id = o.snapshot_id
LEFT JOIN instrument i ON i.symbol = o.symbol;

-- The standard columns side by side.
CREATE VIEW IF NOT EXISTS v_core_wide AS
SELECT s.dataset, s.trade_date, s.capture_time, s.candles, r.symbol, r.description,
       COALESCE(i.klass, 'unmapped') AS klass, COALESCE(i.sector, 'Unmapped') AS sector,
       COALESCE(i.industry, 'Unmapped') AS industry,
       MAX(CASE WHEN o.metric = 'price_pct'       THEN o.value END) AS price_pct,
       MAX(CASE WHEN o.metric = 'oi_pct'          THEN o.value END) AS oi_pct,
       MAX(CASE WHEN o.metric = 'rvol_pct'        THEN o.value END) AS rvol_pct,
       MAX(CASE WHEN o.metric = 'oi_added_pct'    THEN o.value END) AS oi_added_pct,
       MAX(CASE WHEN o.metric = 'oi_reduced_pct'  THEN o.value END) AS oi_reduced_pct,
       MAX(CASE WHEN o.metric = 'oi_added_bars'   THEN o.value END) AS oi_added_bars,
       MAX(CASE WHEN o.metric = 'oi_reduced_bars' THEN o.value END) AS oi_reduced_bars,
       MAX(CASE WHEN o.metric = 'above_pd_vwap'   THEN o.value END) AS above_pd_vwap,
       MAX(CASE WHEN o.metric = 'above_pd_high'   THEN o.value END) AS above_pd_high,
       MAX(CASE WHEN o.metric = 'above_pd_low'    THEN o.value END) AS above_pd_low,
       MAX(CASE WHEN o.metric = 'ov_fut_pct'      THEN o.value END) AS ov_fut_pct,
       MAX(CASE WHEN o.metric = 'ov_cash_pct'     THEN o.value END) AS ov_cash_pct
FROM snapshot_row r
JOIN snapshot s ON s.id = r.snapshot_id
LEFT JOIN observation o ON o.snapshot_id = r.snapshot_id AND o.symbol = r.symbol
LEFT JOIN instrument i ON i.symbol = r.symbol
GROUP BY s.id, r.symbol;
"""

DEFAULT_CONFIG = {
    "port": 8765,
    "market_open": "09:15",
    "market_close": "15:30",
    "default_timeframe_min": 15,
    "rvol_active": 100,
    "oi_event_above": 100,
    "oi_patterns": {"shock_min": 200, "shock_max_bars": 2, "steady_min_bars": 3, "steady_min_share": 0.3,
                    "window_candles": 4, "window_min_bars": 2},
    "thin_group_n": 3,
    "broad_agree_share": 0.7,
    "narrow_top2_share": 0.6,
    "sector_map": "reference/sector_map.md",
    "overrides": "reference/instrument_overrides.csv",
    "inbox_enabled": True,
    "poll_seconds": 5,
    "split_sector_min_names": 30,
    "skew_flag_pp": 0.5,
    "heat_clamp_price_pct": 2.0,
    "heat_clamp_interval_pp": 0.5,
    "default_scope": "all",
    "ignore_symbols": ["ES1!", "USDINR1!"],
    "index_symbols": {"NIFTY": "NIFTY 50", "BANKNIFTY": "BANK NIFTY"},
    "timeframes": [5, 15, 30, 75],
    "score_breadth_share": 0.6,
    "score_oi_high_pct": 1.5,
    "score_oi_rise_pp": 0.25,
    "heat_clamp_oi_pct": 3.0,
    "heat_rvol_max": 250,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = ROOT / "reference" / "config.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        for k, v in data.items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k] = {**cfg[k], **{a: b for a, b in v.items() if not a.startswith("_")}}
            else:
                cfg[k] = v
    return cfg


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("DROP VIEW IF EXISTS v_core_wide")  # views are rebuilt on every start, so new columns appear
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('data_version', '0')")
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', '1')")
    conn.commit()


def bump_version(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'data_version'")


def data_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key = 'data_version'").fetchone()
    return int(row[0]) if row else 0


# ---------------------------------------------------------------- metric registry

def load_registry_file() -> dict:
    p = ROOT / "reference" / "metrics.json"
    return json.loads(p.read_text(encoding="utf-8"))


def sync_registry(conn: sqlite3.Connection) -> None:
    """Upsert the built-in metrics from reference/metrics.json. Auto-registered ones are kept."""
    reg = load_registry_file()
    for i, m in enumerate(reg["metrics"]):
        aliases = sorted({norm_header(a) for a in m.get("aliases", [])} | {norm_header(m["label"])})
        conn.execute(
            """INSERT INTO metric(key, label, kind, aliases, description, sort_order, builtin, first_seen)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?)
               ON CONFLICT(key) DO UPDATE SET label = excluded.label, kind = excluded.kind,
                 aliases = excluded.aliases, description = excluded.description,
                 sort_order = excluded.sort_order, builtin = 1""",
            (m["key"], m["label"], m["kind"], json.dumps(aliases), m.get("description", ""), i,
             now_ist().strftime("%Y-%m-%d %H:%M")),
        )
    conn.commit()


def stale_builtin_metrics(conn: sqlite3.Connection) -> list[str]:
    """Metrics to retire: built-in ones that metrics.json no longer lists (for example after a key was renamed),
    and auto-registered ones whose header a built-in metric now claims (for example 'OI added bars', stored as
    x_oi_added_bars before the registry knew it)."""
    reg = load_registry_file()["metrics"]
    keys = {m["key"] for m in reg}
    claimed = set()
    for m in reg:
        claimed |= {norm_header(a) for a in m.get("aliases", [])} | {norm_header(m["label"])}
    out = []
    for key, builtin, aliases in conn.execute("SELECT key, builtin, aliases FROM metric"):
        if builtin and key not in keys:
            out.append(key)
        elif not builtin and set(json.loads(aliases or "[]")) & claimed:
            out.append(key)
    return out


def identity_aliases() -> dict:
    reg = load_registry_file()
    ident = reg.get("identity", {})
    return {
        "symbol": {norm_header(a) for a in ident.get("symbol", ["symbol"])},
        "description": {norm_header(a) for a in ident.get("description", ["description"])},
    }


def metrics(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT key, label, kind, aliases, description, sort_order, builtin FROM metric ORDER BY sort_order, key"
    ).fetchall()
    return [
        {"key": r[0], "label": r[1], "kind": r[2], "aliases": json.loads(r[3]),
         "description": r[4] or "", "order": r[5], "builtin": bool(r[6])}
        for r in rows
    ]


# ---------------------------------------------------------------- sector map

SECTION_RE = re.compile(r"^##\s+(.+?)\s+\((\d+)\)\s*$")


def parse_sector_map(text: str) -> list[dict]:
    """Read the '## Sector (n)' tables of FO_TradingView_Sector_Map_*.md."""
    out, sector = [], None
    for line in text.splitlines():
        m = SECTION_RE.match(line.strip())
        if m:
            sector = m.group(1).strip()
            continue
        if line.startswith("## "):
            sector = None
            continue
        if sector and line.lstrip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 5 and cells[0].isdigit():
                _, nse, tv, company, industry = cells
                out.append({
                    "symbol": norm_symbol(tv) or norm_symbol(nse),
                    "nse_symbol": nse.strip().upper(),
                    "company": company,
                    "sector": sector,
                    "industry": industry,
                })
    return out


def read_overrides(path: Path) -> list[dict]:
    if not path.exists():
        return []
    lines = [ln for ln in path.read_text(encoding="utf-8-sig").splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    out = []
    for row in csv.DictReader(io.StringIO("\n".join(lines))):
        sym = norm_symbol(row.get("symbol", ""))
        if not sym:
            continue
        klass = (row.get("class") or "stock").strip().lower()
        if klass not in ("stock", "unmapped", "index", "future"):
            klass = "stock"
        out.append({
            "symbol": sym, "klass": klass,
            "sector": (row.get("sector") or "").strip() or ("Benchmarks" if klass in ("index", "future") else "Unmapped"),
            "industry": (row.get("industry") or "").strip() or "Unmapped",
            "company": (row.get("company") or "").strip(),
        })
    return out


def load_reference(conn: sqlite3.Connection, cfg: dict) -> dict:
    """Rebuild the map and override rows of the instrument table. Returns a short report."""
    map_path = (ROOT / cfg["sector_map"]).resolve()
    ov_path = (ROOT / cfg["overrides"]).resolve()
    rows = parse_sector_map(map_path.read_text(encoding="utf-8")) if map_path.exists() else []
    ovs = read_overrides(ov_path)
    conn.execute("DELETE FROM instrument WHERE source IN ('map', 'override')")
    for r in rows:
        conn.execute(
            "INSERT OR REPLACE INTO instrument(symbol, nse_symbol, company, sector, industry, klass, source) "
            "VALUES (?, ?, ?, ?, ?, 'stock', 'map')",
            (r["symbol"], r["nse_symbol"], r["company"], r["sector"], r["industry"]),
        )
        if r["nse_symbol"] != r["symbol"]:  # BAJAJ-AUTO as well as BAJAJ_AUTO
            conn.execute(
                "INSERT OR REPLACE INTO instrument(symbol, nse_symbol, company, sector, industry, klass, source) "
                "VALUES (?, ?, ?, ?, ?, 'stock', 'map')",
                (r["nse_symbol"], r["nse_symbol"], r["company"], r["sector"], r["industry"]),
            )
    for o in ovs:
        conn.execute(
            "INSERT OR REPLACE INTO instrument(symbol, nse_symbol, company, sector, industry, klass, source) "
            "VALUES (?, ?, ?, ?, ?, ?, 'override')",
            (o["symbol"], o["symbol"], o["company"], o["sector"], o["industry"], o["klass"]),
        )
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('sector_map', ?)", (str(map_path.name),))
    bump_version(conn)
    conn.commit()
    sectors = sorted({r["sector"] for r in rows})
    return {"map_file": map_path.name, "stocks": len(rows), "sectors": len(sectors), "overrides": len(ovs)}


FUTURE_RE = re.compile(r"\d!$")
KNOWN_INDICES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX",
                 "CNXIT", "CNXPHARMA", "CNXAUTO", "CNXFMCG", "CNXMETAL", "CNXREALTY", "CNXENERGY",
                 "CNXPSUBANK", "CNXINFRA", "CNXMEDIA", "INDIAVIX"}


def auto_class(symbol: str, description: str) -> tuple[str, str, str]:
    """(klass, sector, industry) for a symbol that is not in the map or the overrides."""
    d = (description or "").lower()
    if FUTURE_RE.search(symbol) or "futures" in d:
        return "future", "Benchmarks", "Futures"
    if symbol in KNOWN_INDICES or d.endswith(" index") or d.endswith(" index futures"):
        return "index", "Benchmarks", "Index"
    return "unmapped", "Unmapped", "Unmapped"


def instrument_lookup(conn: sqlite3.Connection) -> dict:
    out = {}
    for sym, nse, company, sector, industry, klass, source in conn.execute(
            "SELECT symbol, nse_symbol, company, sector, industry, klass, source FROM instrument"):
        out[sym] = {"company": company, "sector": sector, "industry": industry, "klass": klass, "source": source}
    return out


def classify(symbol: str, description: str, lookup: dict) -> dict:
    hit = lookup.get(symbol)
    if hit and hit["source"] in ("map", "override"):
        return hit
    klass, sector, industry = auto_class(symbol, description)
    return {"company": description, "sector": sector, "industry": industry, "klass": klass, "source": "auto"}
