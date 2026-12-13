"""Forward Atlas warm-start: the sessions before the database history, from the local cash bhavcopy archive.

Why: the database keeps daily history from `history_start` (1 Sep 2026), which is too short for the canonical
gates (H40 resilience, H20 leadership): on the database alone every gate is unknown and the map is empty. The
gates need the earlier 2026 sessions, which exist as the original NSE cash bhavcopy ZIPs on the same machine.

How (read-only, in memory, at publication only):
  1. A frozen manifest (a private sidecar file, never committed) lists every archive session before the boundary
     with its file name and SHA-256, and a few overlap sessions at and after the boundary. It is made once with
     scripts/atlas_warmstart_manifest.py and changes only when someone re-freezes it.
  2. Each listed ZIP is checked (present, same bytes, name date = date inside the file) and turned into
     clean.stock_eod_1d rows exactly as the app's own loader does: nse/load_raw.read_udiff, the same numeric
     conversion, then nse/build_clean's series rule (EQ, then BE, then BZ). A later or revised file for a frozen
     session, or an archive session missing from the manifest, stops the warm-start.
  3. At publication the prefix is joined to the database tail in a private in-memory DuckDB (no second handle to
     the live database, no write anywhere): the calendar must continue exactly at the boundary, the overlap
     sessions must match the database row for row, and every price jump across the boundary must be a registered
     corporate action. The unchanged atlas_inputs.from_database then reads the combined data, so returns,
     eligibility and groups come from the same code as before.

Prefix rows are archive reconstructions under today's assumed reference, not point-in-time observations; the
payload says so in its source. When the warm-start is configured but unavailable, publication fails with the
reason: there is no fallback to fixtures, oracles or a shorter history.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
import hashlib
import json
from pathlib import Path
import re

import numpy as np

CONTRACT = "MarketPulse.atlas-warmstart/1"
ROOT = Path(__file__).resolve().parents[3]
SWITCH = ROOT / "config" / "atlas.json"
NAME_DATE = re.compile(r"_(\d{8})_F_")
CLEAN = ("trade_date", "symbol", "series", "open", "high", "low", "close", "last", "prev_close", "vwap", "volume",
         "turnover_rs", "trades", "delivery_qty", "delivery_pct", "is_fno", "adj_factor")
COMPARE = ("series", "open", "high", "low", "close", "prev_close", "volume", "turnover_rs", "trades")
MAIN_SERIES = ("EQ", "BE", "BZ")


class Unavailable(RuntimeError):
    """The warm-start cannot be verified: the map is not published (no fallback)."""


# ---------------------------------------------------------------- configuration
def config(path: Path = SWITCH):
    """{"manifest": Path, "zip_dir": Path} from config/atlas.json "warmstart", or None when not configured."""
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ws = cfg.get("warmstart") if isinstance(cfg, dict) else None
    if not isinstance(ws, dict) or not ws.get("manifest"):
        return None
    zip_dir = ws.get("cash_zip_dir")
    if not zip_dir:
        from market_pulse.nse import settings as S
        zip_dir = Path(S.settings()["paths"]["source_daily"]) / "cash_bhavcopy"
    resolve = lambda p: Path(p) if Path(p).is_absolute() else ROOT / p
    return {"manifest": resolve(ws["manifest"]), "zip_dir": resolve(zip_dir)}


def signature(cfg=None):
    """A cheap stamp of the manifest file and the archive folder (re-read only when either changes)."""
    cfg = cfg if cfg is not None else config()
    if cfg is None:
        return None
    out = []
    for p in (cfg["manifest"], cfg["zip_dir"]):
        try:
            st = p.stat()
            out.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            out.append("missing")
    return "|".join(out)


def muhurat_days():
    from market_pulse.nse import settings as S
    return {date.fromisoformat(d) for d in S.settings().get("muhurat_days", [])}


# ---------------------------------------------------------------- archive files
def name_date(name: str):
    canonical = re.sub(r"_corrected(?:_\d+)?", "", name, flags=re.I)
    m = NAME_DATE.search(canonical)
    if not m:
        return None
    try:
        return date(int(m.group(1)[:4]), int(m.group(1)[4:6]), int(m.group(1)[6:]))
    except ValueError:
        return None


def archive(zip_dir: Path):
    """{session: [file paths]} for every cash bhavcopy ZIP in the folder (corrected copies included)."""
    out = {}
    for f in sorted(Path(zip_dir).rglob("BhavCopy_NSE_CM_*")):
        if f.is_file() and not f.name.endswith(".part"):
            d = name_date(f.name)
            if d is not None:
                out.setdefault(d, []).append(f)
    return out


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_rows(path: Path, session: date):
    """clean.stock_eod_1d rows from one cash bhavcopy ZIP, as the app's loader and clean builder make them
    (delivery, VWAP and F&O flags are not in this file and stay empty; the map does not read them)."""
    import pandas as pd
    from market_pulse.nse.load_raw import read_udiff
    df, inside = read_udiff(Path(path))
    if inside != session:
        raise Unavailable(f"{Path(path).name}: the date inside the file is {inside}, the manifest says {session}")
    for c, kind in (("fin_instrm_id", "int"), ("opn_pric", "f"), ("hgh_pric", "f"), ("lw_pric", "f"),
                    ("cls_pric", "f"), ("last_pric", "f"), ("prvs_clsg_pric", "f"), ("ttl_tradg_vol", "int"),
                    ("ttl_trf_val", "f"), ("ttl_nb_of_txs_exctd", "int")):           # load_raw.insert's conversion
        num = pd.to_numeric(df[c].astype("string").str.replace(",", "", regex=False), errors="coerce")
        df[c] = num.round().astype("Int64") if kind == "int" else num.astype("float64")
    df = df.drop_duplicates(["trad_dt", "fin_instrm_id", "scty_srs"], keep="first")   # raw table key, first kept
    df = df[df["scty_srs"].isin(MAIN_SERIES)].copy()
    df["_rank"] = df["scty_srs"].map({"EQ": 0, "BE": 1}).fillna(2)
    df = df.sort_values(["tckr_symb", "_rank"], kind="stable").drop_duplicates("tckr_symb", keep="first")
    out = pd.DataFrame({
        "trade_date": pd.to_datetime(df["trad_dt"]).dt.date, "symbol": df["tckr_symb"].astype(str),
        "series": df["scty_srs"].astype(str), "open": df["opn_pric"], "high": df["hgh_pric"], "low": df["lw_pric"],
        "close": df["cls_pric"], "last": df["last_pric"], "prev_close": df["prvs_clsg_pric"], "vwap": np.nan,
        "volume": df["ttl_tradg_vol"], "turnover_rs": df["ttl_trf_val"], "trades": df["ttl_nb_of_txs_exctd"],
        "delivery_qty": pd.array([pd.NA] * len(df), dtype="Int64"), "delivery_pct": np.nan,
        "is_fno": pd.array([pd.NA] * len(df), dtype="boolean"), "adj_factor": 1.0})
    return out.sort_values("symbol").reset_index(drop=True)


# ---------------------------------------------------------------- manifest
def make_manifest(zip_dir: Path, boundary: date, overlap: int = 5) -> dict:
    """Freeze every archive session before `boundary` and `overlap` sessions from it. A session with more than one
    file (a corrected copy) is refused: resolve it before freezing."""
    files = archive(zip_dir)
    entries = {"prefix": [], "overlap": []}
    later = sorted(d for d in files if d >= boundary)[:overlap]
    for d in sorted(files):
        if d >= boundary and d not in later:
            continue
        if len(files[d]) != 1:
            raise Unavailable(f"{d}: {len(files[d])} archive files ({', '.join(f.name for f in files[d])}); "
                              "keep one before freezing")
        f = files[d][0]
        entries["prefix" if d < boundary else "overlap"].append(
            {"session": d.isoformat(), "file": f.name, "sha256": sha256(f)})
    if not entries["prefix"]:
        raise Unavailable(f"No archive sessions before {boundary}")
    return {"contract": CONTRACT, "source": "NSE CM UDiFF cash bhavcopy (original ZIPs)",
            "boundary": boundary.isoformat(), **entries}


def read_manifest(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise Unavailable(f"Warm-start manifest not found ({Path(path).name}); "
                          "freeze it with scripts/atlas_warmstart_manifest.py") from None
    try:
        man = json.loads(raw)
    except ValueError:
        raise Unavailable("Warm-start manifest is not valid JSON") from None
    if not isinstance(man, dict) or man.get("contract") != CONTRACT:
        raise Unavailable("Warm-start manifest has the wrong contract")
    try:
        boundary = date.fromisoformat(man["boundary"])
        prefix = [(date.fromisoformat(e["session"]), str(e["file"]), str(e["sha256"])) for e in man["prefix"]]
        overlap = [(date.fromisoformat(e["session"]), str(e["file"]), str(e["sha256"])) for e in man.get("overlap", [])]
    except (KeyError, TypeError, ValueError) as exc:
        raise Unavailable(f"Warm-start manifest is malformed ({exc})") from None
    days = [d for d, _, _ in prefix]
    if not days or days != sorted(set(days)) or days[-1] >= boundary:
        raise Unavailable("Warm-start manifest prefix must be unique, ordered sessions before the boundary")
    later = [d for d, _, _ in overlap]
    if later != sorted(set(later)) or (later and later[0] < boundary):
        raise Unavailable("Warm-start overlap sessions must be unique, ordered and on or after the boundary")
    return boundary, prefix, overlap, hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class Prefix:
    boundary: date
    calendar: tuple          # (session, session_type, use_in_analysis) for every frozen archive session
    rows: object             # pandas DataFrame in clean.stock_eod_1d columns, sessions before the boundary
    overlap: dict            # session -> DataFrame (archive rows at and after the boundary, for the boundary check)
    manifest_sha256: str
    stamp: str

    @property
    def sessions(self):
        return tuple(d for d, _, use in self.calendar if use)


_CACHE = {}


def load_prefix(manifest: Path, zip_dir: Path, muhurat=None, pause=None) -> Prefix:
    """The verified prefix. Re-verified each call from file listings and stats (cheap); the ZIPs are re-read and
    re-hashed only when a file's size or modification time changes. `pause` is called before each ZIP is read
    (the background publisher passes its yield-or-cancel point; it changes no value)."""
    import pandas as pd
    boundary, prefix, overlap, man_sha = read_manifest(manifest)
    muhurat = muhurat_days() if muhurat is None else set(muhurat)
    files = archive(zip_dir)
    frozen = {d for d, _, _ in prefix}
    for d in sorted(files):
        if d < boundary and d not in frozen:
            raise Unavailable(f"Archive session {d} is not in the frozen manifest; re-freeze it")
    for d, name, _ in prefix + overlap:
        found = files.get(d, [])
        if [f.name for f in found] != [name]:
            if not any(f.name == name for f in found):
                raise Unavailable(f"Warm-start file for {d} is missing ({name})")
            extra = [f.name for f in found if f.name != name]
            raise Unavailable(f"Revised archive for {d}: {', '.join(extra)} is not in the frozen manifest; re-freeze it")
    stats = []
    for d, name, _ in prefix + overlap:
        f = files[d][0]
        st = f.stat()
        stats.append((name, st.st_size, st.st_mtime_ns))
    key = (man_sha, str(zip_dir), tuple(stats), tuple(sorted(muhurat)))
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    rows, over = [], {}
    for d, name, digest in prefix + overlap:
        if pause is not None:
            pause()
        f = files[d][0]
        if sha256(f) != digest:
            raise Unavailable(f"Warm-start file for {d} has changed since it was frozen ({name})")
        df = clean_rows(f, d)
        if d < boundary:
            rows.append(df)
        else:
            over[d] = df
    calendar = tuple((d, "muhurat" if d in muhurat else "regular", d not in muhurat) for d, _, _ in prefix)
    use = [d for d, _, u in calendar if u]
    stamp = (f"warm-start {len(use)} archive sessions {use[0]}..{use[-1]} joined at {boundary} "
             f"(manifest {man_sha[:16]}; assumed current reference; reconstructed, not dated observations)")
    pre = Prefix(boundary, calendar, pd.concat(rows, ignore_index=True), over, man_sha, stamp)
    _CACHE.clear()
    _CACHE[key] = pre
    return pre


# ---------------------------------------------------------------- boundary checks (pure)
def _same(a, b):
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    fa = None if a is None or (isinstance(a, float) and np.isnan(a)) else float(a)
    fb = None if b is None or (isinstance(b, float) and np.isnan(b)) else float(b)
    return fa == fb


def check_overlap(session: date, archive_rows, tail_rows):
    """The archive and the database must agree row for row on an overlap session."""
    import pandas as pd
    a = archive_rows.set_index("symbol")
    t = tail_rows.set_index("symbol")
    only_a, only_t = sorted(set(a.index) - set(t.index)), sorted(set(t.index) - set(a.index))
    if only_a or only_t:
        raise Unavailable(f"Boundary overlap {session}: archive-only {only_a[:5]}, database-only {only_t[:5]}")
    bad = []
    for sym in a.index:
        for c in COMPARE:
            x, y = a.at[sym, c], t.at[sym, c]
            x = None if x is pd.NA else x
            y = None if y is pd.NA else y
            if not _same(x, y):
                bad.append(f"{sym}.{c} {x} vs {y}")
    if bad:
        raise Unavailable(f"Boundary overlap {session}: {len(bad)} values differ, e.g. {'; '.join(bad[:3])}")
    return len(a)


def check_continuity(last_rows, first_rows, first_session: date, actions):
    """Across the boundary, each stock's reported previous close must be the archive's last close, unless a
    registered corporate action takes effect on the first database session. Returns (checked, explained)."""
    prev = dict(zip(last_rows["symbol"], last_rows["close"]))
    explained, bad, checked = 0, [], 0
    acted = {s for s, d in actions if d == first_session}
    for sym, pc in zip(first_rows["symbol"], first_rows["prev_close"]):
        c = prev.get(sym)
        if c is None or pc is None or not np.isfinite(c) or not np.isfinite(pc):
            continue
        checked += 1
        if abs(pc - c) <= 1e-9 * max(1.0, abs(c)):
            continue
        if sym in acted:
            explained += 1
        else:
            bad.append(f"{sym} {c} -> {pc}")
    if bad:
        raise Unavailable(f"Price break across the boundary without a registered action: {'; '.join(bad[:5])}"
                          f"{' and more' if len(bad) > 5 else ''}")
    return checked, explained


# ---------------------------------------------------------------- composition (in memory) and inputs
INTS = ("volume", "trades", "delivery_qty")
FLOATS = ("open", "high", "low", "close", "last", "prev_close", "vwap", "turnover_rs", "delivery_pct", "adj_factor")


def nullable(frame):
    """Masked pandas types, so a missing value goes into the in-memory table as NULL (as in the database), never
    as a float NaN."""
    out = frame.copy()
    for c in FLOATS:
        out[c] = out[c].astype("Float64")
    for c in INTS:
        out[c] = out[c].astype("Float64").round().astype("Int64")
    out["is_fno"] = out["is_fno"].astype("boolean")
    for c in ("symbol", "series"):
        out[c] = out[c].astype(object)
    return out


TRADING_DAY = """CREATE TABLE ref.trading_day (trade_date DATE PRIMARY KEY, session_type VARCHAR NOT NULL,
    use_in_analysis BOOLEAN NOT NULL, is_stock_expiry BOOLEAN)"""
STOCK_EOD = """CREATE TABLE clean.stock_eod_1d (trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, series VARCHAR,
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, last DOUBLE, prev_close DOUBLE, vwap DOUBLE, volume BIGINT,
    turnover_rs DOUBLE, trades BIGINT, delivery_qty BIGINT, delivery_pct DOUBLE, is_fno BOOLEAN,
    adj_factor DOUBLE DEFAULT 1, PRIMARY KEY (trade_date, symbol))"""


@dataclass(frozen=True)
class Tail:
    """What the warm-start needs from the live database, read once on the engine's own reader and handed over whole:
    the calendar through `session`, the clean daily rows from the boundary, and the dated reference observations.
    Nothing else holds these objects after the hand-over, so the background job never touches the live database."""
    session: date
    boundary: date
    calendar: tuple          # (trade_date, session_type, use_in_analysis, is_stock_expiry) rows, ordered
    rows: object             # pandas DataFrame in clean.stock_eod_1d columns, boundary..session
    observations: tuple | None   # intel.reference_observation rows (None: the table does not exist)
    first: date              # first analysis session in the database


def read_tail(conn, session: date, boundary: date) -> Tail:
    """The database part of the warm-start (read-only, on the caller's connection; nothing is written)."""
    import pandas as pd
    from . import reference
    tail_cal = conn.execute("""SELECT trade_date, session_type, use_in_analysis, is_stock_expiry FROM ref.trading_day
                               WHERE trade_date <= ? ORDER BY trade_date""", [session]).fetchall()
    if not tail_cal:
        raise Unavailable("The database has no sessions to join")
    if tail_cal[0][0] < boundary:
        raise Unavailable(f"The database already holds sessions before the warm-start boundary {boundary} "
                          f"(from {tail_cal[0][0]}); the manifest no longer fits this database")
    first = next((d for d, _, use, _ in tail_cal if use), None)
    if first != boundary:
        raise Unavailable(f"The database history starts on {first}, the warm-start boundary is {boundary}")
    cols = ", ".join(CLEAN)
    tail = conn.execute(f"SELECT {cols} FROM clean.stock_eod_1d WHERE trade_date BETWEEN ? AND ? "
                        "ORDER BY trade_date, symbol", [boundary, session]).df()
    tail["trade_date"] = pd.to_datetime(tail["trade_date"]).dt.date
    observations = None
    if reference.has_table(conn, "intel", "reference_observation"):
        observations = tuple(tuple(r) for r in conn.execute("""SELECT observed_at, content_sha256, payload_json
                                           FROM intel.reference_observation ORDER BY observed_at""").fetchall())
    return Tail(session, boundary, tuple(tuple(r) for r in tail_cal), tail, observations, first)


def compose_from(tail: Tail, pre: Prefix, register: Path, pause=None):
    """A private in-memory database holding the prefix and the handed-over database tail. No live handle."""
    import duckdb
    from . import membership_history
    from .corporate_actions import Registry
    pause = pause or (lambda: None)
    if tail.boundary != pre.boundary:
        raise Unavailable(f"The warm-start boundary changed from {tail.boundary} to {pre.boundary} during the build")
    session, rows, tail_cal, first = tail.session, tail.rows, tail.calendar, tail.first
    cols = ", ".join(CLEAN)
    overlap = 0
    for d, arch in sorted(pre.overlap.items()):
        if d <= session:
            overlap += check_overlap(d, arch, rows[rows["trade_date"] == d])
    last = pre.sessions[-1]
    actions = [(e.symbol, e.ex_date) for e in Registry.load(register).events]
    checked, explained = check_continuity(pre.rows[pre.rows["trade_date"] == last],
                                          rows[rows["trade_date"] == first], first, actions)
    pause()
    mem = duckdb.connect(":memory:")
    try:
        mem.execute("CREATE SCHEMA ref; CREATE SCHEMA clean")
        mem.execute(TRADING_DAY)
        mem.executemany("INSERT INTO ref.trading_day VALUES (?, ?, ?, NULL)", [list(c) for c in pre.calendar])
        mem.executemany("INSERT INTO ref.trading_day VALUES (?, ?, ?, ?)", [list(r) for r in tail_cal])
        mem.execute(STOCK_EOD)
        for frame in (pre.rows, rows):
            pause()
            mem.register("_rows", nullable(frame[list(CLEAN)]))
            mem.execute(f"INSERT INTO clean.stock_eod_1d ({cols}) SELECT {cols} FROM _rows")
            mem.unregister("_rows")
        mem.execute(membership_history.DDL)
        if tail.observations:
            mem.executemany("INSERT INTO intel.reference_observation VALUES (?, ?, ?)",
                            [list(r) for r in tail.observations])
    except Exception:
        mem.close()
        raise
    report = {"boundary": pre.boundary.isoformat(), "prefix_sessions": len(pre.sessions),
              "tail_sessions": sum(1 for _, _, use, _ in tail_cal if use), "overlap_rows": overlap,
              "continuity_checked": checked, "continuity_explained_by_register": explained,
              "manifest_sha256": pre.manifest_sha256}
    return mem, report


def compose(conn, session: date, pre: Prefix, register: Path):
    """A private in-memory database holding the prefix and the database tail through `session`. `conn` is the
    engine's own read connection: nothing is written to it and no other handle to the live file is opened."""
    return compose_from(read_tail(conn, session, pre.boundary), pre, register)


@dataclass(frozen=True)
class Evidence:
    """Everything a background build needs from the live database, read on the engine's own reader.
    Database-only (no warm-start configured): `inputs` holds the finished MathInputs. Warm-start: `tail` holds the
    database part, and the archive part, the joins and the map are done later without the live database."""
    session: date
    assumed: object
    register: Path
    cfg: dict | None
    manifest_sha256: str | None = None
    tail: Tail | None = None
    inputs: object = None


def snapshot(conn, session: date, *, assumed=None, register: Path = None, settings=None, cfg="config") -> Evidence:
    """The engine-thread part of `inputs`: only the live-database reads (bounded: the database tail)."""
    from . import atlas_inputs
    register = register or atlas_inputs.REGISTER
    cfg = config() if cfg == "config" else cfg
    if cfg is None:
        m = atlas_inputs.from_database(conn, session, assumed=assumed, register=register, settings=settings)
        return Evidence(session, assumed, register, None, inputs=m)
    boundary, _prefix, _overlap, man_sha = read_manifest(cfg["manifest"])
    return Evidence(session, assumed, register, cfg, man_sha, read_tail(conn, session, boundary))


def inputs_from(ev: Evidence, *, settings=None, pause=None):
    """The rest of `inputs`, without the live database: archive prefix, checks, private join and MathInputs."""
    from . import atlas_inputs
    if ev.cfg is None:
        return ev.inputs, None
    pre = load_prefix(ev.cfg["manifest"], ev.cfg["zip_dir"], pause=pause)
    if pre.manifest_sha256 != ev.manifest_sha256:
        raise Unavailable("The warm-start manifest changed during the build; the map waits for the next build")
    mem, report = compose_from(ev.tail, pre, ev.register, pause)
    try:
        if pause is not None:
            pause()
        m = atlas_inputs.from_database(mem, ev.session, assumed=ev.assumed, register=ev.register, settings=settings)
    finally:
        mem.close()
    if tuple(m.sessions[:len(pre.sessions)]) != pre.sessions:
        raise Unavailable("The combined calendar does not start with the frozen archive sessions")
    m = replace(m, source=f"{m.source} + {pre.stamp}", fingerprint=f"{m.fingerprint}:ws{pre.manifest_sha256[:16]}")
    return m, report


def inputs(conn, session: date, *, assumed=None, register: Path = None, settings=None, cfg="config"):
    """MathInputs for the map: database alone when no warm-start is configured, otherwise prefix + tail.
    The same two parts the background publisher runs on two threads: `snapshot` (live reader) then `inputs_from`."""
    ev = snapshot(conn, session, assumed=assumed, register=register, settings=settings, cfg=cfg)
    return inputs_from(ev, settings=settings)
