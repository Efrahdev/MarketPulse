"""Validate and store a new NSE delivery report in the operating DuckDB."""
import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
from io import StringIO
from pathlib import PurePath

MAX_BYTES = 5 * 1024 * 1024
REQUIRED = {"SYMBOL", "SERIES", "DATE1", "DELIV_QTY", "DELIV_PER", "TTL_TRD_QNTY"}


def ingest(db, body, name, now):
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Upload the original UTF-8 NSE delivery CSV.") from None
    reader = csv.DictReader(StringIO(text), skipinitialspace=True)
    reader.fieldnames = [field.strip().upper() for field in reader.fieldnames or ()]
    if not REQUIRED.issubset(reader.fieldnames):
        raise ValueError("Use the NSE full bhavcopy CSV with delivery quantity and percentage.")
    digest = hashlib.sha256(body).hexdigest()
    dates, rows = set(), {}
    for row in reader:
        if (row.get("SERIES") or "").strip() != "EQ":
            continue
        try:
            day = datetime.strptime(row["DATE1"].strip(), "%d-%b-%Y").date()
            dates.add(day)
            if row["DELIV_PER"].strip() == "-" and row["DELIV_QTY"].strip() == "-":
                continue
            symbol = row["SYMBOL"].strip()
            traded = int(row["TTL_TRD_QNTY"].strip())
            delivered = int(row["DELIV_QTY"].strip())
            pct = Decimal(row["DELIV_PER"].strip())
            if not symbol or day > now.date() or not 0 <= delivered <= traded or not 0 <= pct <= 100:
                raise ValueError
            if traded and abs(pct - Decimal(100 * delivered) / traded) > Decimal("0.015"):
                raise ValueError
        except (ValueError, InvalidOperation, AttributeError, TypeError):
            raise ValueError(f"Invalid NSE delivery figures at CSV line {reader.line_num}.") from None
        if symbol in rows:
            raise ValueError(f"Duplicate EQ symbol in the report ({symbol}).")
        rows[symbol] = [day, symbol, delivered, pct, traded, digest, now]
    if len(dates) != 1 or not rows:
        raise ValueError("Each report must contain eligible EQ delivery readings for one session.")
    day = dates.pop()
    name = PurePath(name.replace("\\", "/")).name[:160] or f"delivery_{day}.csv"
    db.execute("BEGIN")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS market.nse_delivery_files (
            file_sha VARCHAR PRIMARY KEY, trade_date DATE, file_name VARCHAR, received_at TIMESTAMPTZ,
            eq_rows INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS market.nse_delivery_observations (
            trade_date DATE, symbol VARCHAR, delivery_qty BIGINT, delivery_pct DECIMAL(5,2),
            traded_qty BIGINT, file_sha VARCHAR, received_at TIMESTAMPTZ, PRIMARY KEY (file_sha, symbol))""")
        exists = db.execute("SELECT 1 FROM market.nse_delivery_files WHERE file_sha=?", [digest]).fetchone()
        if not exists:
            db.execute("INSERT INTO market.nse_delivery_files VALUES (?,?,?,?,?)",
                       [digest, day, name, now, len(rows)])
            db.executemany("INSERT INTO market.nse_delivery_observations VALUES (?,?,?,?,?,?,?)", list(rows.values()))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return {"day": day, "rows": len(rows), "duplicate": bool(exists)}
