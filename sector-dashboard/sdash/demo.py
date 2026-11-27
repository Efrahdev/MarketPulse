"""Demo day: 25 synthetic scans (09:30 to 15:30 at 15 minutes) built around the real 12:15 paste.

The 12:15 scan reuses the real columns of your 26 Nov paste. The morning scans are Brownian bridges
that end on those real values; the afternoon scans continue from them with a market dip and recovery,
sector drifts and stock noise. The files follow the Screener 2 version 2.05 layout (10 columns, the
last two being OI added bars and OI reduced bars; the old OV % columns are gone). Synthetic in every scan:
  OI added bars / reduced    the day's count of unusual candles so far, consistent with the readings;
  OI added % / OI reduced %  the paste used the old Screener 2 meaning (a share of today's candles).
                             The demo keeps how many unusual candles each stock had by 12:15, places
                             them in the morning, and writes each candle's reading in today's meaning:
                             its size against its average, 100 = average. Some stocks get one large
                             shock, others a run of small tremors just above 100, so both show. Everything is seeded by name, so the files are
identical on every run. They are written to sample/demo/ as CSV, the same format as a live upload,
and live in the 'demo' dataset, which can be removed from the Data tab.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
import random
from pathlib import Path

from . import db, ingest
from .util import parse_value

DEMO_DIR = db.ROOT / "sample" / "demo"
REAL_FILE = db.ROOT / "sample" / "2026-11-26_1215_15m.tsv"
DEMO_DATE = "2026-11-26"
K = 12       # the real paste: 12:15 = 12 completed 15-minute candles
K_END = 25   # 15:30


def _rng(*parts) -> random.Random:
    h = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return random.Random(int(h[:16], 16))


def _bridge(rng: random.Random, k: int = K) -> list:
    """Brownian bridge: starts and ends at 0 (so the 12:15 scan matches the real file exactly)."""
    w = [0.0]
    for _ in range(k):
        w.append(w[-1] + rng.gauss(0, 1))
    return [w[i] - (i / k) * w[k] for i in range(k + 1)]


def _walk(rng: random.Random, k: int) -> list:
    w = [0.0]
    for _ in range(k):
        w.append(w[-1] + rng.gauss(0, 1))
    return w


SHAPE = {  # how a group's morning move unfolds (exponent of k/K) and an optional hump
    "Technology Services": (0.35, 0.0),
    "Non-Energy Minerals": (1.6, 0.0),
    "Real Estate Development": (1.2, 0.0),
    "Major Banks": (0.9, 0.9),
    "Regional Banks": (0.9, 0.8),
}
AFTERNOON = {  # extra drift (Price % points) by 15:30 for some groups, so the afternoon tells a story
    "Technology Services": 0.7,
    "Real Estate Development": -1.6,
    "Major Banks": 0.9,
    "Regional Banks": 0.7,
    "Consumer Non-Durables": 0.6,
    "Non-Energy Minerals": -0.8,
    "Utilities": -0.6,
}


def _market_afternoon(u: float) -> float:
    """A dip into 13:45-14:00, then a late recovery."""
    return -0.75 * math.sin(math.pi * u) ** 1.5 + 0.3 * u


def _fmt(v):
    return "" if v is None else f"{v:.9g}"


def generate(out_dir: Path = DEMO_DIR) -> list:
    rows = [ln.split("\t") for ln in REAL_FILE.read_text(encoding="utf-8").strip().split("\n")]
    header, body = rows[0], rows[1:]
    lookup = {r["symbol"]: r for r in db.parse_sector_map((db.ROOT / "reference" / "sector_map.md").read_text("utf-8"))}
    col = {h: i for i, h in enumerate(header)}
    market = _bridge(_rng("market"))
    sector_noise, sector_aft = {}, {}
    scans = {k: [] for k in range(1, K_END + 1)}

    for r in body:
        sym = r[0]
        info = lookup.get(sym, {})
        sector, industry = info.get("sector", "Other"), info.get("industry", "Other")
        if sector not in sector_noise:
            sector_noise[sector] = _bridge(_rng("sector", sector))
            sector_aft[sector] = _walk(_rng("sector-pm", sector), K_END - K)
        rng = _rng("stock", sym)
        val = lambda name: parse_value(r[col[name]])[0]
        fp, fo, fv = val("Price %"), val("OI %"), val("RVOL %")
        fa, fr = val("OI added %"), val("OI reduced %")
        fvw, fh, fl = val("Above PD VWAP"), val("Above PD high"), val("Above PD low")

        # ---- price: morning bridge to the real value, then the afternoon
        expo, hump = SHAPE.get(industry, SHAPE.get(sector, (0.8, 0.0)))
        sigma = 0.16 + 0.05 * min(abs(fp), 6)
        idio = _bridge(rng)
        price = [fp * (k / K) ** expo + hump * math.sin(math.pi * k / K)
                 + sigma * (0.5 * market[k] + 0.6 * sector_noise[sector][k] + 0.6 * idio[k]) for k in range(K + 1)]
        beta = 0.6 + 0.8 * rng.random()
        drift = AFTERNOON.get(industry, AFTERNOON.get(sector, rng.gauss(0, 0.35)))
        pm = _walk(rng, K_END - K)
        for j in range(1, K_END - K + 1):
            u = j / (K_END - K)
            price.append(fp + beta * (1 + abs(fp) / 6) * _market_afternoon(u) + drift * u
                         + 0.12 * sector_aft[sector][j] + 0.55 * sigma * pm[j])

        # ---- net OI %: morning bridge, then a drift that partly follows the afternoon price move
        oi_b = _bridge(rng)
        oi = [None] * (K_END + 1)
        if fo is not None:
            for k in range(K + 1):
                oi[k] = fo * (k / K) ** 0.9 + 0.25 * oi_b[k]
            oi_walk = _walk(rng, K_END - K)
            oi_drift = rng.gauss(0, 0.8) + 0.5 * (price[K_END] - fp) * (1 if rng.random() < 0.6 else -1)
            for j in range(1, K_END - K + 1):
                oi[K + j] = fo + oi_drift * (j / (K_END - K)) + 0.2 * oi_walk[j]

        # ---- RVOL: settles towards its real level in the morning, wanders around it later
        rv_b = _bridge(rng)
        rvol = [None] * (K_END + 1)
        if fv is not None:
            for k in range(K + 1):
                rvol[k] = max(5.0, fv * (1 + 0.45 * (1 - k / K) * math.tanh(rv_b[k] / 2)))
            rv_walk = _walk(rng, K_END - K)
            for j in range(1, K_END - K + 1):
                move = abs(price[K + j] - fp)
                rvol[K + j] = max(5.0, fv * (1 + 0.18 * math.tanh(rv_walk[j] / 3)) * (1 + 0.08 * move))

        # ---- unusual OI events: the real 12:15 counts placed in the morning, new ones drawn in the afternoon
        def events(freq):
            if freq is None:
                return None
            for den in (K, K + 1):
                c = freq * den / 100
                if abs(c - round(c)) < 0.02:
                    break
            c = int(round(freq * den / 100))
            cand = sorted(rng.sample(range(1, K + 1), min(c, K))) if c else []
            rate = min(0.5, 0.04 + 0.6 * c / den)
            cand += [k for k in range(K + 1, K_END + 1) if rng.random() < rate]
            return set(cand)

        ev_a, ev_r = events(fa), events(fr)
        if ev_a is not None and ev_r is not None:
            ev_r -= ev_a  # one candle either adds or cuts OI

        def unusual(evs):
            """Each unusual candle's size against its average: a run of tremors, sometimes one big shock."""
            out = {k: 100.5 + abs(rng.gauss(0, 14)) for k in sorted(evs)}
            if out and rng.random() < (0.55 if len(out) <= 2 else 0.2):
                out[rng.choice(sorted(out))] = 180 + 280 * rng.random()
            return out

        mag_a = unusual(ev_a or set())
        mag_r = unusual(ev_r or set())

        def oi_reading(k):
            """(OI added %, OI reduced %) for candle k, as Screener 2 (2.03+) writes them."""
            if fa is None and fr is None:
                return "", ""
            if k in mag_a:
                return f"{mag_a[k]:.2f}", "0"
            if k in mag_r:
                return "0", f"{mag_r[k]:.2f}"
            prev_oi = oi[k - 1] if k >= 1 and oi[k - 1] is not None else None
            trend = 0 if prev_oi is None or oi[k] is None else (1 if oi[k] > prev_oi else -1)
            size = 4 + 94 * rng.random() ** 1.4  # an ordinary candle: below its average
            if rng.random() < 0.5 + 0.25 * trend:
                return f"{size:.2f}", "0"
            return "0", f"{size:.2f}"

        # previous-day thresholds (Price % terms), consistent with the real 12:15 flags
        uu = lambda a, b: a + (b - a) * rng.random()
        if fh == 1:
            pdh = fp * uu(0.3, 0.85) if fp > 0 else fp - 0.05
        else:
            pdh = max(fp, 0) + uu(0.15, 1.2)
        if fl == 1:
            pdl = min(fp, 0) - uu(0.15, 1.2)
        else:
            pdl = fp * uu(0.3, 0.85) if fp < 0 else fp + 0.05
        if fvw == 1:
            vw = pdl + uu(0.2, 0.8) * (min(fp, pdh) - pdl) if fp > pdl else fp - 0.01
        else:
            lo = max(fp, pdl)
            vw = lo + uu(0.2, 0.8) * (pdh - lo) if pdh >= fp else fp + 0.01

        for k in range(1, K_END + 1):
            add_s, red_s = oi_reading(k)
            # Screener 2 columns 9 and 10: unusual candles from 09:15 up to and including candle k
            bars = ["", ""] if fa is None and fr is None else [str(sum(1 for c in mag_a if c <= k)), str(sum(1 for c in mag_r if c <= k))]
            if k == K:  # the real paste, with today's OI added/reduced meaning and the bar counts
                row = list(r[:len(header)])
                row[col["OI added %"]], row[col["OI reduced %"]] = add_s, red_s
                scans[k].append(row + bars)
                continue
            p = price[k]
            scans[k].append([
                sym, r[1], _fmt(p), _fmt(oi[k]), _fmt(rvol[k]),
                add_s, red_s,
                str(int(p > vw)), str(int(p > pdh)), str(int(p > pdl)), *bars,
            ])

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("*.tsv")) + list(out_dir.glob("*.csv")):
        old.unlink()
    full_header = header + ["OI added bars", "OI reduced bars"]
    written = []
    for k in range(1, K_END + 1):
        minutes = 9 * 60 + 15 + 15 * k
        name = f"{DEMO_DATE}_{minutes // 60:02d}{minutes % 60:02d}_15m.csv"
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(full_header)
        w.writerows(scans[k])
        (out_dir / name).write_text(buf.getvalue(), encoding="utf-8", newline="")
        written.append(name)
    return written


def write_real_csv() -> Path:
    """A CSV to try the upload panel with: the demo's 12:15 scan (real values, today's OI meaning)."""
    out = REAL_FILE.with_suffix(".csv")
    out.write_bytes((DEMO_DIR / f"{DEMO_DATE}_1215_15m.csv").read_bytes())
    return out


def load_demo(conn, cfg) -> int:
    ingest.delete_dataset(conn, "demo")
    files = sorted(DEMO_DIR.glob("*.csv"))
    n = 0
    for p in files:
        date, hhmm, tf = ingest.meta_from_filename(p.name)
        src = "demo: real 12:15 values, synthetic OI added/reduced % and bar counts" if hhmm == "12:15" else "demo: synthetic"
        ingest.ingest(conn, cfg, dataset="demo", date=date, time=hhmm, timeframe=tf or 15,
                      file_bytes=p.read_bytes(), filename=src)
        n += 1
    return n


# ---------------------------------------------------------------- first run and removal
# The demo loads once, on the very first start of a new database. A flag in the meta table
# records that, so removing the demo is permanent: an empty database stays empty after a restart.

def _flag(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _set_flag(conn, key, value):
    with conn:
        conn.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def seed_on_first_run(conn, cfg) -> int:
    """Load the demo only when this database has never held data. Returns scans loaded (0 if none)."""
    if _flag(conn, "first_run_done") == "1":
        return 0
    n = 0
    empty = conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0] == 0
    if empty and cfg.get("load_demo_on_first_run", True):
        n = load_demo(conn, cfg)
    _set_flag(conn, "first_run_done", "1")
    return n


def remove_demo(conn) -> int:
    """Delete every demo scan. Live scans are never touched. The demo does not come back on restart."""
    n = ingest.delete_dataset(conn, "demo")
    _set_flag(conn, "first_run_done", "1")
    return n


def reset_all(conn) -> int:
    """Delete every scan in every dataset (live and demo). The sector map and settings stay."""
    with conn:
        n = conn.execute("DELETE FROM snapshot").rowcount
        db.bump_version(conn)
    _set_flag(conn, "first_run_done", "1")
    return n


def has_demo(conn) -> bool:
    return conn.execute("SELECT 1 FROM snapshot WHERE dataset = 'demo' LIMIT 1").fetchone() is not None

