"""Turn a paste or a file (TSV, CSV, XLSX) into a stored snapshot, with checks."""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import db
from .util import (candles_so_far, norm_header, norm_symbol, now_ist, parse_date, parse_time,
                   parse_value, slug)

# The standard column order, used only when a paste arrives without a header row.
DEFAULT_ORDER = ["Symbol", "Description", "Price %", "OI %", "RVOL %", "OI added %", "OI reduced %",
                 "Above PD VWAP", "Above PD high", "Above PD low"]


class IngestError(ValueError):
    pass


# ---------------------------------------------------------------- reading tables

def decode_bytes(b: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = b.decode(enc)
            if enc == "utf-16" and "\x00" in text:
                continue
            return text
        except UnicodeDecodeError:
            continue
    return b.decode("latin-1")


def split_rows(text: str) -> list[list[str]]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return []
    sample = lines[:5]
    if any("\t" in ln for ln in sample):
        rows = []
        for ln in lines:
            cells = ln.split("\t")
            rows.append([c[1:-1] if len(c) >= 2 and c[0] == c[-1] == '"' else c for c in cells])
        return rows
    delim = ";" if sum(ln.count(";") for ln in sample) > sum(ln.count(",") for ln in sample) else ","
    return [row for row in csv.reader(lines, delimiter=delim)]


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(data: bytes) -> list[list[str]]:
    """Minimal reader for the first worksheet of an .xlsx file (no third-party packages)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
          "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise IngestError("the file is not a valid .xlsx workbook") from e
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    first = wb.find("m:sheets/m:sheet", ns)
    rid = first.get(f"{{{ns['r']}}}id")
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = None
    for rel in rels.findall("rel:Relationship", ns):
        if rel.get("Id") == rid:
            target = rel.get("Target")
    if not target:
        target = "worksheets/sheet1.xml"
    target = target.lstrip("/")
    path = target if target.startswith("xl/") else "xl/" + target
    sheet = ET.fromstring(z.read(path))
    rows = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", ns):
            ref, t = c.get("r", ""), c.get("t", "n")
            v = c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{ns['m']}}}t"))
            elif t == "b" and v is not None:
                val = "1" if v.text == "1" else "0"
            else:
                val = v.text if v is not None and v.text is not None else ""
            idx = _col_index(ref) if ref else len(cells)
            cells[idx] = val
        if cells:
            width = max(cells) + 1
            rows.append([cells.get(i, "") for i in range(width)])
    return rows


def rows_to_tsv(rows: list[list[str]]) -> str:
    return "\n".join("\t".join(str(c) for c in r) for r in rows) + "\n"


# ---------------------------------------------------------------- parsing

@dataclass
class Parsed:
    columns: list = field(default_factory=list)      # [(kind, key, header)] kind: symbol|description|metric|skip
    records: list = field(default_factory=list)      # [(symbol, description, {key: (value, raw)})]
    warnings: list = field(default_factory=list)
    new_metrics: list = field(default_factory=list)  # [{key, label, kind}]
    matched: list = field(default_factory=list)      # metric labels matched to the registry


def parse_rows(rows: list[list[str]], registry: list[dict], ident: dict) -> Parsed:
    p = Parsed()
    if not rows:
        raise IngestError("nothing to read: the paste is empty")

    # Header row: the first row with a Symbol-like cell.
    header_i = None
    for i, r in enumerate(rows[:10]):
        if any(norm_header(c) in ident["symbol"] for c in r):
            header_i = i
            break
    if header_i is None:
        first = rows[0]
        if len(first) == len(DEFAULT_ORDER) and parse_value(first[2])[0] is not None:
            p.warnings.append("No header row found; assumed the standard 10-column order "
                              "(Symbol, Description, Price %, OI %, RVOL %, OI added %, OI reduced %, "
                              "Above PD VWAP, Above PD high, Above PD low).")
            header, body = DEFAULT_ORDER, rows
        else:
            raise IngestError("no header row with a 'Symbol' column was found. Copy the table including its header.")
    else:
        if header_i > 0:
            p.warnings.append(f"Skipped {header_i} line(s) above the header row.")
        header, body = rows[header_i], rows[header_i + 1:]

    alias_map = {}
    for m in registry:
        for a in m["aliases"]:
            alias_map.setdefault(a, m["key"])
    used = set()
    pending_new = []  # (col index, key, header)
    for ci, h in enumerate(header):
        nh = norm_header(h)
        if not nh:
            p.columns.append(("skip", None, h))
            continue
        if nh in ident["symbol"] and "symbol" not in used:
            p.columns.append(("symbol", "symbol", h)); used.add("symbol"); continue
        if nh in ident["description"] and "description" not in used:
            p.columns.append(("description", "description", h)); used.add("description"); continue
        key = alias_map.get(nh)
        if key is None:
            key = "x_" + slug(h)
            pending_new.append((ci, key, h.strip()))
        if key in used:
            p.warnings.append(f"Column '{h}' repeats '{key}'; only the first one is used.")
            p.columns.append(("skip", None, h))
            continue
        used.add(key)
        p.columns.append(("metric", key, h))
        if not key.startswith("x_"):
            p.matched.append(h.strip())
    if "symbol" not in used:
        raise IngestError("no Symbol column was found.")

    known = {m["key"] for m in registry}
    for _, key, h in pending_new:
        if key in known:
            continue  # registered earlier as an auto column
        p.new_metrics.append({"key": key, "label": h, "kind": None})

    sym_ci = next(i for i, c in enumerate(p.columns) if c[0] == "symbol")
    desc_ci = next((i for i, c in enumerate(p.columns) if c[0] == "description"), None)
    seen, dupes, bad_cells = set(), [], {}
    for r in body:
        if sym_ci >= len(r):
            continue
        sym = norm_symbol(r[sym_ci])
        if not sym or norm_header(sym) in ident["symbol"]:
            continue
        if sym in seen:
            dupes.append(sym)
            continue
        seen.add(sym)
        desc = r[desc_ci].strip() if desc_ci is not None and desc_ci < len(r) else ""
        vals = {}
        for ci, (kind, key, h) in enumerate(p.columns):
            if kind != "metric":
                continue
            raw = r[ci] if ci < len(r) else ""
            v, ok = parse_value(raw)
            if not ok:
                bad_cells.setdefault(key, []).append(sym)
            vals[key] = (v, raw.strip())
        p.records.append((sym, desc, vals))

    if not p.records:
        raise IngestError("the header was found but there are no data rows under it.")
    if dupes:
        p.warnings.append(f"Duplicate symbols kept once (first row wins): {', '.join(sorted(set(dupes)))}.")

    # Decide the kind of brand-new columns from their values.
    for nm in p.new_metrics:
        vals = [rec[2][nm["key"]][0] for rec in p.records if nm["key"] in rec[2]]
        nonnull = [v for v in vals if v is not None]
        bad = len(bad_cells.get(nm["key"], []))
        if bad > len(nonnull):
            nm["kind"] = "text"
        elif nonnull and all(v in (0.0, 1.0) for v in nonnull):
            nm["kind"] = "flag"
        else:
            nm["kind"] = "number"
    text_keys = {nm["key"] for nm in p.new_metrics if nm["kind"] == "text"}
    for key, syms in bad_cells.items():
        if key in text_keys:
            continue
        label = next((h for k, kk, h in p.columns if kk == key), key)
        p.warnings.append(f"'{label}': {len(syms)} cell(s) are not numbers and were stored as missing "
                          f"(e.g. {', '.join(syms[:4])}).")
    if p.new_metrics:
        p.warnings.append("New column(s) registered automatically: "
                          + ", ".join(f"{m['label']} ({m['kind']})" for m in p.new_metrics) + ".")
    return p


# ---------------------------------------------------------------- checks

def old_format_check(records, candles: int) -> dict | None:
    """Screener 2 before version 2.03 exported OI added/reduced % as a share of today's candles (k/N x 100).
    Since 2.03 they are the candle's size against its average. Values that sit exactly on a k/N grid
    almost certainly come from the old export."""
    vals = []
    for sym, _, mv in records:
        for key in ("oi_added_pct", "oi_reduced_pct"):
            x = mv.get(key, (None, ""))[0]
            if x is not None and x != 0:
                vals.append((sym, x))
    if len(vals) < 8 or candles <= 0:
        return None

    def fits(x, n):
        k = x * n / 100.0
        return 0 < x <= 100 and abs(k - round(k)) < 0.02

    best = max(sum(1 for _, x in vals if fits(x, n)) / len(vals) for n in range(max(1, candles - 2), candles + 3))
    return {"values": len(vals), "grid_share": round(best, 3), "old_format": best >= 0.9}


def both_sides(records) -> list[str]:
    """One candle either adds or cuts OI, so OI added % and OI reduced % cannot both be above zero."""
    out = []
    for sym, _, mv in records:
        a, r = mv.get("oi_added_pct", (None, ""))[0], mv.get("oi_reduced_pct", (None, ""))[0]
        if a is not None and r is not None and a > 0 and r > 0:
            out.append(sym)
    return sorted(out)


def bars_check(records, candles: int, thr: float = 100.0) -> list[str]:
    """Screener 2 columns 9 and 10 (OI added / reduced bars) checked against the capture time and against
    the selected candle's own reading. The count includes the selected candle, so a reading above the
    threshold needs a count of at least 1, and no count can exceed the candles completed so far."""
    over, short, frac = [], [], []
    for sym, _, mv in records:
        for kind, bk, pk in (("added", "oi_added_bars", "oi_added_pct"), ("reduced", "oi_reduced_bars", "oi_reduced_pct")):
            b = mv.get(bk, (None, ""))[0]
            if b is None:
                continue
            if b < 0 or abs(b - round(b)) > 1e-6:
                frac.append(sym)
                continue
            if candles and b > candles:
                over.append(sym)
            x = mv.get(pk, (None, ""))[0]
            if x is not None and x > thr + 1e-6 and b < 1:
                short.append(f"{sym} ({kind})")
    out = []
    uniq = lambda xs: sorted(set(xs))
    if over:
        u = uniq(over)
        out.append(f"OI added/reduced bars is larger than the {candles} candles this capture time gives, for "
                   f"{', '.join(u[:8])}{' ...' if len(u) > 8 else ''}. The capture time is probably too early.")
    if short:
        out.append(f"OI added/reduced % is above {thr:g} but the bar count is 0 for {', '.join(short[:8])}"
                   f"{' ...' if len(short) > 8 else ''}. Screener 2 counts the selected candle itself, so this "
                   "should not happen: check that the export is from Screener 2 version 2.05.")
    if frac:
        u = uniq(frac)
        out.append(f"OI bar counts are not whole numbers for {', '.join(u[:8])}{' ...' if len(u) > 8 else ''}.")
    return out


def ingest(conn: sqlite3.Connection, cfg: dict, *, dataset: str = "live", date: str, time: str,
           timeframe, text: str | None = None, file_bytes: bytes | None = None,
           filename: str | None = None, extra_warnings: list | None = None) -> dict:
    dataset = (dataset or "live").strip() or "live"
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", dataset):
        raise IngestError("dataset name may use letters, digits, '-' and '_' only.")
    date = parse_date(date)
    time = parse_time(time)
    try:
        tf = int(str(timeframe).strip().lower().rstrip("m").strip())
    except (TypeError, ValueError):
        raise IngestError("candle timeframe is missing or not a whole number of minutes.")
    if not 1 <= tf <= 375:
        raise IngestError("candle timeframe must be between 1 and 375 minutes.")

    if file_bytes is not None:
        if (filename or "").lower().endswith((".xlsx", ".xlsm")):
            rows = read_xlsx(file_bytes)
        else:
            rows = split_rows(decode_bytes(file_bytes))
    else:
        rows = split_rows(text or "")
    raw_text = rows_to_tsv(rows)

    registry = db.metrics(conn)
    parsed = parse_rows(rows, registry, db.identity_aliases())
    ignore = {x.upper() for x in cfg.get("ignore_symbols", [])}
    ignored = sorted(sym for sym, _, _ in parsed.records if sym.upper() in ignore)
    if ignored:
        parsed.records = [r for r in parsed.records if r[0].upper() not in ignore]
    candles = candles_so_far(time, tf, cfg["market_open"], cfg["market_close"])

    warnings = list(extra_warnings or []) + list(parsed.warnings)
    if time < cfg["market_open"] or time > "15:45":
        warnings.append(f"Capture time {time} is outside the session ({cfg['market_open']}-{cfg['market_close']} IST).")
    if candles == 0:
        warnings.append("No completed candle yet at this capture time: OI added/reduced % cannot be read.")
    lookup = db.instrument_lookup(conn)
    klass_of = {sym: db.classify(sym, desc, lookup)["klass"] for sym, desc, _ in parsed.records}
    stock_rows = [r for r in parsed.records if klass_of[r[0]] in ("stock", "unmapped")]
    has_bars = any(mv.get("oi_added_bars", (None, ""))[0] is not None or mv.get("oi_reduced_bars", (None, ""))[0] is not None
                   for _, _, mv in stock_rows)
    fmt = None if has_bars else old_format_check(stock_rows, candles)
    if fmt and fmt["old_format"]:
        warnings.append("OI added % and OI reduced % look like the old Screener 2 export (a share of today's "
                        "candles). Since version 2.03 they are this candle's size against its average, and the "
                        "dashboard reads them that way. Re-export this scan with the current Screener 2.")
    warnings += bars_check(stock_rows, candles, float(cfg.get("oi_event_above", 100)))
    both = both_sides(stock_rows)
    if both:
        warnings.append(f"OI added % and OI reduced % are both above zero for {', '.join(both[:8])}"
                        + (" ..." if len(both) > 8 else "") + ". One candle either adds or cuts OI, so "
                        "these readings are left out of the event counts.")

    other_tf = conn.execute(
        "SELECT DISTINCT timeframe_min FROM snapshot WHERE dataset = ? AND trade_date = ? AND capture_time <> ?",
        (dataset, date, time)).fetchall()
    if any(r[0] != tf for r in other_tf):
        warnings.append(f"Other scans on {date} use a different timeframe ({', '.join(str(r[0]) for r in other_tf)} min).")
    prev = conn.execute(
        "SELECT row_count, capture_time FROM snapshot WHERE dataset = ? AND trade_date = ? AND capture_time < ? "
        "ORDER BY capture_time DESC LIMIT 1", (dataset, date, time)).fetchone()
    if prev and len(parsed.records) < 0.9 * prev[0]:
        warnings.append(f"This scan has {len(parsed.records)} rows; the {prev[1]} scan had {prev[0]}.")

    unmapped = [sym for sym, _, _ in parsed.records if klass_of[sym] == "unmapped"]
    benches = [sym for sym, _, _ in parsed.records if klass_of[sym] in ("index", "future")]

    now = now_ist().strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        old = conn.execute("SELECT id FROM snapshot WHERE dataset = ? AND trade_date = ? AND capture_time = ?",
                           (dataset, date, time)).fetchone()
        if old:
            conn.execute("DELETE FROM snapshot WHERE id = ?", (old[0],))
        for i, nm in enumerate(parsed.new_metrics):
            conn.execute(
                "INSERT OR IGNORE INTO metric(key, label, kind, aliases, description, sort_order, builtin, first_seen) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (nm["key"], nm["label"], nm["kind"], json.dumps([norm_header(nm["label"])]),
                 "Registered automatically from a new paste column.", 500 + i, now))
        cur = conn.execute(
            "INSERT INTO snapshot(dataset, trade_date, capture_time, timeframe_min, candles, source, raw_text, "
            "row_count, warnings, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (dataset, date, time, tf, candles, filename or "paste", raw_text, len(parsed.records),
             json.dumps(warnings), now))
        sid = cur.lastrowid
        conn.executemany("INSERT INTO snapshot_row(snapshot_id, symbol, description, row_no) VALUES (?, ?, ?, ?)",
                         [(sid, sym, desc, i) for i, (sym, desc, _) in enumerate(parsed.records)])
        conn.executemany(
            "INSERT INTO observation(snapshot_id, symbol, metric, value, raw) VALUES (?, ?, ?, ?, ?)",
            [(sid, sym, key, v, raw) for sym, _, vals in parsed.records for key, (v, raw) in vals.items()])
        for sym, desc, _ in parsed.records:
            if sym not in lookup:
                klass, sector, industry = db.auto_class(sym, desc)
                conn.execute(
                    "INSERT OR IGNORE INTO instrument(symbol, nse_symbol, company, sector, industry, klass, source) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'auto')", (sym, sym, desc, sector, industry, klass))
        db.bump_version(conn)

    return {
        "ok": True, "snapshot_id": sid, "replaced": bool(old), "dataset": dataset, "date": date,
        "time": time, "timeframe": tf, "candles": candles, "rows": len(parsed.records),
        "matched_columns": parsed.matched, "new_columns": [m["label"] for m in parsed.new_metrics],
        "unmapped": unmapped, "benchmarks": benches, "ignored": ignored, "warnings": warnings,
        "oi_format": fmt,
    }


def delete_snapshot(conn: sqlite3.Connection, snapshot_id: int) -> bool:
    with conn:
        n = conn.execute("DELETE FROM snapshot WHERE id = ?", (snapshot_id,)).rowcount
        db.bump_version(conn)
    return n > 0


def delete_dataset(conn: sqlite3.Connection, dataset: str) -> int:
    with conn:
        n = conn.execute("DELETE FROM snapshot WHERE dataset = ?", (dataset,)).rowcount
        db.bump_version(conn)
    return n


def migrate_metrics(conn: sqlite3.Connection, cfg: dict) -> int:
    """After a metric key is renamed in metrics.json, re-read the stored pastes so every value sits under
    the new key, then drop the old key. Returns the number of scans re-read."""
    stale = db.stale_builtin_metrics(conn)
    if not stale:
        return 0
    marks = ",".join("?" * len(stale))
    with conn:  # the old key must not claim its old column headers while the pastes are re-read
        conn.execute(f"UPDATE metric SET aliases = '[]' WHERE key IN ({marks})", stale)
    used = conn.execute(f"SELECT COUNT(*) FROM observation WHERE metric IN ({marks})", stale).fetchone()[0]
    n = len(reprocess_all(conn, cfg)) if used else 0
    with conn:
        conn.execute(f"DELETE FROM observation WHERE metric IN ({marks})", stale)
        conn.execute(f"DELETE FROM metric WHERE key IN ({marks})", stale)
        db.bump_version(conn)
    return n


def reprocess_all(conn: sqlite3.Connection, cfg: dict) -> list[dict]:
    """Re-parse every stored raw paste with the current registry (after editing metrics.json)."""
    snaps = conn.execute("SELECT dataset, trade_date, capture_time, timeframe_min, raw_text, source "
                         "FROM snapshot ORDER BY dataset, trade_date, capture_time").fetchall()
    out = []
    for ds, d, t, tf, raw, src in snaps:
        res = ingest(conn, cfg, dataset=ds, date=d, time=t, timeframe=tf, text=raw, filename=src)
        out.append({"dataset": ds, "date": d, "time": t, "rows": res["rows"], "warnings": len(res["warnings"])})
    return out


FILENAME_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[ _T-]+(\d{2})[:.\-]?(\d{2})(?:[ _-]+(\d+)m)?", re.I)


def meta_from_filename(name: str):
    """'2026-11-26_1215_15m.tsv' -> ('2026-11-26', '12:15', 15). Missing parts are None."""
    m = FILENAME_RE.search(name)
    if not m:
        return None, None, None
    return m.group(1), f"{m.group(2)}:{m.group(3)}", int(m.group(4)) if m.group(4) else None
