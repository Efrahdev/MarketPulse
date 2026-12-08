"""Institutional overlay (16.1): fortnightly FPI net investment by sector, dropped by hand.

Inbox: data/nse/inbox/fpi/*.csv with columns
    period_end (YYYY-MM-DD), fpi_sector, net_investment_cr, auc_cr (opening equity assets under custody),
    published_on (YYYY-MM-DD, optional)
Each file is loaded once (intel.fpi_flow; re-dropping a file replaces its rows). A report is used only from
availability.fpi_available_at (the day after publication, or period end + 15 days when unknown).

Sector crosswalk: NSDL uses its own sector list. config/fpi_sector_map.csv (fpi_sector, nse_sector,
confidence) maps it; a sector with the same name maps itself ("exact_name"); anything else stays unmapped
and is listed. The same sector flow is never copied onto each stock as if it were stock-level buying.

This overlay is context only (model variant V4 in research). It does not enter M, E or P.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from pathlib import Path

from . import availability
from .settings import ROOT

INBOX = ROOT / "data" / "nse" / "inbox" / "fpi"
MAP = ROOT / "config" / "fpi_sector_map.csv"
COLUMNS = ("period_end", "fpi_sector", "net_investment_cr", "auc_cr")


def load_inbox(conn, inbox: Path = INBOX):
    """Load new or changed CSV files. Returns (files loaded, errors)."""
    if not inbox.exists():
        return 0, []
    loaded, errors = 0, []
    done = {r[0]: r[1] for r in conn.execute(
        "SELECT source_file, max(loaded_at) FROM intel.fpi_flow GROUP BY source_file").fetchall()}
    for path in sorted(inbox.glob("*.csv")):
        stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if path.name in done and done[path.name] is not None and done[path.name] >= stamp:
            continue
        try:
            with path.open(newline="", encoding="utf-8-sig") as file:
                reader = csv.DictReader(file)
                missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
                if missing:
                    raise ValueError(f"missing columns {missing}")
                rows = []
                for r in reader:
                    end = date.fromisoformat(r["period_end"].strip())
                    published = (r.get("published_on") or "").strip()
                    published = date.fromisoformat(published) if published else None
                    rows.append((end, r["fpi_sector"].strip(), _num(r["net_investment_cr"]), _num(r["auc_cr"]),
                                 published, availability.fpi_available_at(end, published), path.name, stamp))
        except (ValueError, KeyError) as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        conn.execute("DELETE FROM intel.fpi_flow WHERE source_file = ?", [path.name])
        conn.executemany("INSERT OR REPLACE INTO intel.fpi_flow VALUES (?,?,?,?,?,?,?,?)", rows)
        loaded += 1
    return loaded, errors


def _num(text):
    text = (text or "").replace(",", "").strip()
    return float(text) if text else None


def crosswalk(nse_sectors):
    """{fpi_sector: (nse_sector, confidence)} from the map file plus exact-name matches."""
    result = {}
    if MAP.exists():
        with MAP.open(newline="", encoding="utf-8-sig") as file:
            for r in csv.DictReader(file):
                if (r.get("fpi_sector") or "").startswith("#"):
                    continue
                result[r["fpi_sector"].strip().lower()] = (r["nse_sector"].strip(), r.get("confidence", "").strip() or "manual")
    for name in nse_sectors:
        result.setdefault(name.lower(), (name, "exact_name"))
    return result


def overlay(conn, decision_time, nse_sectors, rs20_by_sector=None):
    """{"status", "periods", "sectors": {nse_sector: measures}, "unmapped": [...]} as known at decision_time."""
    rows = conn.execute("""
        SELECT period_end, fpi_sector, net_investment_cr, auc_cr, published_on, available_at
        FROM intel.fpi_flow WHERE available_at <= ? ORDER BY period_end""", [decision_time]).fetchall()
    if not rows:
        return {"status": "unavailable",
                "reason": "No FPI fortnightly files loaded (drop CSVs in data/nse/inbox/fpi; see institutional.py)",
                "sectors": {}, "unmapped": []}
    walk = crosswalk(nse_sectors)
    periods = sorted({r[0] for r in rows})
    by_sector, unmapped = {}, set()
    for end, sector, net, auc, published, available in rows:
        hit = walk.get(sector.lower())
        if hit is None:
            unmapped.add(sector)
            continue
        by_sector.setdefault(hit[0], {"confidence": hit[1], "series": {}})
        series = by_sector[hit[0]]["series"]
        prev = series.get(end, (0.0, 0.0))
        series[end] = (prev[0] + (net or 0.0), prev[1] + (auc or 0.0))
    out = {}
    for name, item in by_sector.items():
        ends = sorted(item["series"])
        nets = [item["series"][e][0] for e in ends]
        aucs = [item["series"][e][1] for e in ends]
        latest, auc = nets[-1], aucs[-1]
        streak = 0
        for x in reversed(nets):
            if x == 0 or (streak and (x > 0) != (streak > 0)):
                break
            streak += 1 if x > 0 else -1
        entry = {
            "confidence": item["confidence"], "period_end": ends[-1].isoformat(),
            "net_investment_cr": round(latest, 1),
            "net_to_auc_pct": round(100 * latest / auc, 3) if auc else None,
            "change_vs_previous_cr": round(latest - nets[-2], 1) if len(nets) > 1 else None,
            "cumulative_4_cr": round(sum(nets[-4:]), 1) if len(nets) >= 4 else None,
            "cumulative_6_cr": round(sum(nets[-6:]), 1) if len(nets) >= 6 else None,
            "consecutive_periods": streak,
        }
        if rs20_by_sector and name in rs20_by_sector and rs20_by_sector[name] is not None:
            rs = rs20_by_sector[name]
            entry["flow_momentum_divergence"] = bool((latest > 0) != (rs > 0)) if latest else False
        out[name] = entry
    return {"status": "available", "periods": len(periods), "latest_period": periods[-1].isoformat(),
            "sectors": out, "unmapped": sorted(unmapped),
            "note": "Sector-level flows; never assigned to individual stocks"}

def daily_overlay(conn, result, t, rs20_by_sector=None):
    """Bind institutional data availability to the requested row."""
    from . import availability

    p = result.inputs.panel

    if not 0 <= t < p.T:
        raise IndexError("Institutional overlay row out of range")

    if p.provisional and t == p.T - 1:
        raise ValueError("Daily overlay requires a completed session")

    decision = availability.daily_decision_time(p.sessions[t])

    timeline = getattr(result.inputs,"reference_timeline",None)

    if timeline is None:
        sectors = sorted({
            c.sector
            for c in result.inputs.classification.values()
        })
    else:
        ev = result.evidence["sector"]

        sectors = sorted({
            ev.names[g]
            for g in range(len(ev.ids))
            if ev.matrix_at(t)[g].any()
        })

    return overlay(
        conn,decision,sectors,rs20_by_sector
    )
