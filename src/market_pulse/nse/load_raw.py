"""Load every NSE end-of-day source file into the raw shelf of the master database.

    py -I 5_scripts\\database\\load_raw.py            load anything new (safe to repeat)
    py -I 5_scripts\\database\\load_raw.py --db X     another database file

Rules:
- A file is identified by its SHA-256. The same bytes are never loaded twice (meta.file_load).
- Dates are the trading day INSIDE the file. A file whose inside date differs from its name is logged in
  meta.data_check and skipped.
- A blank (or NSE's '-') is stored as NULL, never 0.
- Quantities stay exactly as NSE publishes them here; the clean shelf converts F&O volume to shares.
- Source files are only read, never changed.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
import zipfile
from pathlib import Path

import pandas as pd

from . import settings as S

UDIFF = ["trad_dt", "biz_dt", "sgmt", "src", "fin_instrm_tp", "fin_instrm_id", "isin", "tckr_symb", "scty_srs",
         "xpry_dt", "fininstrm_actl_xpry_dt", "strk_pric", "optn_tp", "fin_instrm_nm", "opn_pric", "hgh_pric",
         "lw_pric", "cls_pric", "last_pric", "prvs_clsg_pric", "undrlyg_pric", "sttlm_pric", "opn_intrst",
         "chng_in_opn_intrst", "ttl_tradg_vol", "ttl_trf_val", "ttl_nb_of_txs_exctd", "ssn_id", "new_brd_lot_qty",
         "rmks", "rsvd1", "rsvd2", "rsvd3", "rsvd4"]
PARTICIPANT = ["client_type", "future_index_long", "future_index_short", "future_stock_long", "future_stock_short",
               "option_index_call_long", "option_index_put_long", "option_index_call_short", "option_index_put_short",
               "option_stock_call_long", "option_stock_put_long", "option_stock_call_short", "option_stock_put_short",
               "total_long_contracts", "total_short_contracts"]
INDEX = ["index_name", "index_date", "open_index_value", "high_index_value", "low_index_value", "closing_index_value",
         "points_change", "change_pct", "volume", "turnover_rs_cr", "pe", "pb", "div_yield"]
MWPL = ["date", "isin", "scrip_name", "nse_symbol", "mwpl", "open_interest", "future_equivalent_open_interest",
        "limit_for_next_day"]


class LoadError(Exception):
    pass


# ----------------------------------------------------------------------------- readers: file -> (DataFrame, data_date)
def _csv_text(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() == ".zip":
        z = zipfile.ZipFile(io.BytesIO(raw))
        member = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        raw = z.read(member)
    return raw.decode("utf-8-sig", errors="replace")


def _frame(text: str, names: list[str], skip: int = 1) -> pd.DataFrame:
    rows = [r for r in csv.reader(io.StringIO(text))][skip:]
    rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
    width = len(names)
    rows = [(r + [""] * width)[:width] for r in rows]
    df = pd.DataFrame(rows, columns=names, dtype=object)
    return df.replace({"": None, "-": None})


def _date(series: pd.Series, fmt: str) -> pd.Series:
    return pd.to_datetime(series.str.strip().str.title() if series.notna().any() else series,
                          format=fmt, errors="coerce").dt.date


def read_udiff(path: Path):
    df = _frame(_csv_text(path), UDIFF)
    for c in ("trad_dt", "biz_dt", "xpry_dt", "fininstrm_actl_xpry_dt"):
        df[c] = _date(df[c], "%Y-%m-%d")
    return df, df["trad_dt"].dropna().iloc[0]


def read_delivery(path: Path):
    names = ["symbol", "series", "date1", "prev_close", "open_price", "high_price", "low_price", "last_price",
             "close_price", "avg_price", "ttl_trd_qnty", "turnover_lacs", "no_of_trades", "deliv_qty", "deliv_per"]
    df = _frame(_csv_text(path), names)
    df["date1"] = _date(df["date1"], "%d-%b-%Y")
    return df, df["date1"].dropna().iloc[0]


def read_index(path: Path):
    df = _frame(_csv_text(path), INDEX)
    df["index_date"] = _date(df["index_date"], "%d-%m-%Y")
    return df, df["index_date"].dropna().iloc[0]


def read_mwpl(path: Path):
    df = _frame(_csv_text(path), MWPL)
    df["date"] = _date(df["date"], "%d-%b-%Y")
    return df, df["date"].dropna().iloc[0]


def read_ban(path: Path):
    text = _csv_text(path)
    first = text.splitlines()[0]
    m = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", first)
    d = dt.datetime.strptime(m.group(1).title(), "%d-%b-%Y").date()
    df = _frame(text, ["serial_no", "symbol"])
    df["trade_date"] = d
    return df, d


def read_participant(path: Path):
    text = _csv_text(path)
    m = re.search(r"as on ([A-Za-z]{3}) (\d{1,2}), (\d{4})", text.splitlines()[0])
    d = dt.datetime.strptime(" ".join(m.groups()), "%b %d %Y").date()
    df = _frame(text, PARTICIPANT, skip=2)
    df["trade_date"] = d
    return df, d


def read_fii(path: Path):
    import xlrd
    sh = xlrd.open_workbook(str(path)).sheet_by_index(0)
    m = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", str(sh.cell_value(0, 0)))
    d = dt.datetime.strptime(m.group(1).title(), "%d-%b-%Y").date()
    rows = []
    for r in range(sh.nrows):
        v = [str(x).strip() for x in sh.row_values(r)]
        if len(v) >= 7 and v[0] and all(re.fullmatch(r"-?[\d.]+", x or "x") for x in v[1:7]):
            rows.append(v[:7])
    df = pd.DataFrame(rows, columns=["product", "buy_contracts", "buy_amt_cr", "sell_contracts", "sell_amt_cr",
                                     "oi_contracts", "oi_amt_cr"], dtype=object)
    df["trade_date"] = d
    return df, d


def read_short(path: Path):
    df = _frame(_csv_text(path), ["security_name", "symbol_name", "trade_date", "quantity"])
    df["trade_date"] = _date(df["trade_date"], "%d-%b-%Y")
    fd = dt.datetime.strptime(re.search(r"(\d{8})", path.name).group(1), "%d%m%Y").date()
    df["file_date"] = fd
    return df, fd  # data_date = the FILE date; trade_date inside is the previous trading day


def read_deals(path: Path):
    """Read the public NSE bulk or block deals CSV, which can cover multiple sessions."""
    kind = re.search(r"(bulk|block).*deal", path.name, flags=re.I)
    if not kind:
        raise LoadError("could not tell whether the file contains bulk or block deals")
    df = pd.read_csv(io.StringIO(_csv_text(path)), dtype=str)
    aliases = {
        "date": "deal_date", "tradedate": "deal_date", "symbol": "symbol", "securityname": "security_name",
        "clientname": "client_name", "buysell": "buy_sell", "quantitytraded": "quantity", "quantity": "quantity",
        "tradepricewghtavgprice": "trade_price", "tradeprice": "trade_price", "weightedaverageprice": "trade_price",
        "remarks": "remarks",
    }
    df = df.rename(columns=lambda x: aliases.get(re.sub(r"[^a-z]", "", x.lower()), x))
    required = {"deal_date", "symbol", "client_name", "buy_sell", "quantity", "trade_price"}
    if not required.issubset(df.columns):
        raise LoadError("missing NSE deal columns: " + ", ".join(sorted(required - set(df.columns))))
    df["deal_date"] = pd.to_datetime(df["deal_date"].str.strip(), format="mixed", dayfirst=True,
                                     errors="coerce").dt.date
    for col in ("symbol", "client_name", "buy_sell"):
        df[col] = df[col].str.strip()
    df["symbol"] = df["symbol"].str.upper()
    df["buy_sell"] = df["buy_sell"].str.upper().replace({"B": "BUY", "S": "SELL"})
    if df[list(required)].isna().any().any() or not df["buy_sell"].isin(("BUY", "SELL")).all():
        raise LoadError("invalid date or missing required deal value")
    for col in ("quantity", "trade_price"):
        df[col] = pd.to_numeric(df[col].str.replace(",", "", regex=False), errors="raise")
        if df[col].le(0).any():
            raise LoadError(f"deals need positive {col}")
    df["deal_type"] = kind.group(1).lower()
    return df, df["deal_date"].max() if len(df) else None


# source key -> (folder, file glob, name -> date, reader, raw table)
def _ddmmyyyy(name):
    return dt.datetime.strptime(re.search(r"(\d{8})", name).group(1), "%d%m%Y").date()


def _yyyymmdd(name):
    return dt.datetime.strptime(re.search(r"_(\d{8})_F_", name).group(1), "%Y%m%d").date()


def _dd_mon_yyyy(name):
    return dt.datetime.strptime(re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", name).group(1), "%d-%b-%Y").date()


SOURCES = {
    "cash_bhavcopy": ("cash_bhavcopy", "BhavCopy_NSE_CM_*.csv.zip", _yyyymmdd, read_udiff, "raw.cash_bhavcopy_1d"),
    "fo_bhavcopy": ("fo_bhavcopy", "BhavCopy_NSE_FO_*.csv.zip", _yyyymmdd, read_udiff, "raw.fo_bhavcopy_1d"),
    "delivery": ("delivery", "sec_bhavdata_full_*.csv", _ddmmyyyy, read_delivery, "raw.delivery_1d"),
    "index_close": ("index_close", "ind_close_all_*.csv", _ddmmyyyy, read_index, "raw.index_close_1d"),
    "combined_oi_mwpl": ("combined_oi_mwpl", "combineoi_*.zip", _ddmmyyyy, read_mwpl, "raw.combined_oi_mwpl_1d"),
    "fo_ban_list": ("fo_ban_list", "fo_secban_*.csv", _ddmmyyyy, read_ban, "raw.fo_ban_1d"),
    "participant_oi": ("participant_oi", "fao_participant_oi_*.csv", _ddmmyyyy, read_participant, "raw.participant_oi_1d"),
    "participant_vol": ("participant_vol", "fao_participant_vol_*.csv", _ddmmyyyy, read_participant, "raw.participant_vol_1d"),
    "fii_derivative_stats": ("fii_derivative_stats", "fii_stats_*.xls", _dd_mon_yyyy, read_fii, "raw.fii_derivative_stats_1d"),
    "short_selling": ("short_selling", "shortselling_*.csv", _ddmmyyyy, read_short, "raw.short_selling_1d"),
    "bulk_block_deals": ("bulk_block_deals", "*.csv", None, read_deals, "raw.bulk_block_deals"),
}


# ----------------------------------------------------------------------------- insert with type conversion
def table_types(con, table: str) -> dict:
    schema, name = table.split(".")
    return {c: t for c, t in con.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema=? AND table_name=?",
        [schema, name]).fetchall()}


def insert(con, table: str, df: pd.DataFrame, load_id: int) -> tuple[int, int]:
    """Insert with numeric conversion. Returns (rows inserted, cells that were not numbers -> NULL)."""
    types = table_types(con, table)
    df = df[[c for c in df.columns if c in types]].copy()
    bad = 0
    for c in df.columns:
        t = types[c]
        if t in ("BIGINT", "INTEGER", "DOUBLE"):
            raw = df[c]
            num = pd.to_numeric(raw.astype("string").str.replace(",", "", regex=False), errors="coerce")
            bad += int((raw.notna() & num.isna()).sum())
            if t in ("BIGINT", "INTEGER"):
                num = num.round().astype("Int64")
            df[c] = num
    df["load_id"] = load_id
    before = con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
    con.register("_df", df)
    cols = ", ".join(f'"{c}"' for c in df.columns)
    action = "INSERT" if table == "raw.bulk_block_deals" else "INSERT OR IGNORE"
    con.execute(f"{action} INTO {table} ({cols}) SELECT {cols} FROM _df")
    con.unregister("_df")
    after = con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
    return after - before, bad


def check(con, load_id, d, symbol, name, severity, detail):
    con.execute("INSERT INTO meta.data_check (load_id, trade_date, symbol, check_name, severity, detail) "
                "VALUES (?, ?, ?, ?, ?, ?)", [load_id, d, symbol, name, severity, detail])


def validate(con, key: str, load_id: int, d: dt.date) -> None:
    """Per-file checks. Results go to meta.data_check so nothing fails silently."""
    if key == "cash_bhavcopy":
        for sym, srs, o, h, l, c in con.execute(
                "SELECT tckr_symb, scty_srs, opn_pric, hgh_pric, lw_pric, cls_pric FROM raw.cash_bhavcopy_1d "
                "WHERE load_id=? AND scty_srs IN ('EQ','BE','BZ') AND (hgh_pric < lw_pric OR cls_pric > hgh_pric "
                "OR cls_pric < lw_pric)", [load_id]).fetchall():
            check(con, load_id, d, sym, "price_outside_day_range", "warn", f"{srs} o={o} h={h} l={l} c={c}")
        n = con.execute("SELECT count(*) FROM raw.cash_bhavcopy_1d WHERE load_id=? AND ttl_tradg_vol < 0",
                        [load_id]).fetchall()[0][0]
        if n:
            check(con, load_id, d, None, "negative_volume", "error", f"{n} rows")
    if key == "delivery":
        for sym, q, v in con.execute(
                "SELECT symbol, deliv_qty, ttl_trd_qnty FROM raw.delivery_1d WHERE load_id=? AND deliv_qty > ttl_trd_qnty",
                [load_id]).fetchall():
            check(con, load_id, d, sym, "delivery_above_volume", "error", f"deliv {q} > traded {v}")
        n = con.execute("SELECT count(*) FROM raw.delivery_1d WHERE load_id=? AND series='EQ' AND deliv_qty IS NULL",
                        [load_id]).fetchall()[0][0]
        if n:
            check(con, load_id, d, None, "eq_delivery_blank", "warn", f"{n} EQ rows without delivery")
    if key == "fo_bhavcopy":
        for sym, oi, lot in con.execute(
                "SELECT tckr_symb, opn_intrst, new_brd_lot_qty FROM raw.fo_bhavcopy_1d WHERE load_id=? "
                "AND fin_instrm_tp='STF' AND new_brd_lot_qty > 0 AND opn_intrst % new_brd_lot_qty <> 0",
                [load_id]).fetchall():
            check(con, load_id, d, sym, "oi_not_multiple_of_lot", "warn", f"OI {oi} lot {lot}: OI may not be in shares")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_all(con, only: set[str] | None = None, verbose: bool = True, before: dt.date | None = None) -> dict:
    """Import every new NSE file on disk. `before`: only files dated before it (pipeline.py passes today
    while some of today's reports are not published yet, so a day is imported whole or not at all)."""
    start = dt.date.fromisoformat(S.settings()["history_start"])
    done = {r[0] for r in con.execute("SELECT file_sha256 FROM meta.file_load WHERE status IN ('loaded','duplicate')").fetchall()}
    summary = {}
    for key, (folder, pattern, name_date, reader, table) in SOURCES.items():
        if only and key not in only:
            continue
        source_folder = S.path("source_daily") / folder
        files = list(source_folder.rglob(pattern))
        files += [p for p in source_folder.rglob("*_corrected*") if p.is_file() and p not in files]
        files.sort(key=lambda p: ("_corrected" in p.name.lower(), p.stat().st_mtime_ns, str(p)))
        loaded = skipped = failed = 0
        for f in files:
            if f.name.endswith(".part"):
                continue
            try:
                canonical = re.sub(r"_corrected(?:_\d+)?", "", f.name, flags=re.I)
                nd = name_date(canonical) if name_date else None
            except Exception:
                continue
            if nd and nd < start:
                continue
            if before and nd and nd >= before:
                continue
            h = sha256(f)
            if h in done:
                skipped += 1
                continue
            rel = str(f.relative_to(S.ROOT))
            load_id = con.execute("SELECT nextval('meta.load_id_seq')").fetchall()[0][0]
            try:
                df, d = reader(f)
                if nd and key != "short_selling" and d != nd:
                    raise LoadError(f"date inside the file is {d}, the name says {nd}")
                con.execute("BEGIN")
                if "_corrected" in f.name.lower() and nd:
                    con.execute(f"DELETE FROM {table} WHERE load_id IN "
                                "(SELECT load_id FROM meta.file_load WHERE source = ? AND status = 'loaded' "
                                "AND lower(regexp_replace(file_name, '_corrected(_[0-9]+)?', '', 'i')) = lower(?))",
                                [key, canonical])
                n, bad = insert(con, table, df, load_id)
                if n < len(df):
                    check(con, load_id, d, None, "duplicate_key_rows_skipped", "warn", f"{len(df) - n} of {len(df)} rows")
                if bad:
                    check(con, load_id, d, None, "non_numeric_cells_to_null", "info", f"{bad} cells")
                validate(con, key, load_id, d)
                con.execute("INSERT INTO meta.file_load (load_id, source, file_name, file_path, file_sha256, data_date, "
                            "row_count, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'loaded')",
                            [load_id, key, f.name, rel, h, d, n])
                con.execute("COMMIT")
                done.add(h)
                loaded += 1
            except Exception as e:  # noqa: BLE001
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    pass
                con.execute("INSERT INTO meta.file_load (load_id, source, file_name, file_path, file_sha256, data_date, "
                            "row_count, status, message) VALUES (?, ?, ?, ?, ?, ?, 0, 'failed', ?)",
                            [load_id, key, f.name, rel, h, nd, str(e)[:500]])
                check(con, load_id, nd, None, "file_failed", "error", f"{f.name}: {e}"[:500])
                failed += 1
        summary[key] = {"files": len(files), "loaded": loaded, "already": skipped, "failed": failed}
        if verbose:
            S.progress(f"  {key:22s} files {len(files):3d}  loaded {loaded:3d}  already {skipped:3d}  failed {failed:3d}")
    return summary

