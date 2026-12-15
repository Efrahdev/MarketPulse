"""Rebuild the ref and clean shelves from the raw shelf (safe to repeat: clean is always rebuilt in full).

    py -I 5_scripts\\database\\build_clean.py

Units: quantities in SHARES (F&O volume = contracts x lot size; OI is already in shares in NSE's UDiFF file),
money in rupees unless the column ends in _cr, percentages as plain numbers. Blanks stay NULL.
"""
from __future__ import annotations

import json

import pandas as pd

from . import adjust, settings as S
from market_pulse.web.market_view import reference

MAIN_SERIES = "('EQ','BE','BZ')"


def build_ref(con) -> None:
    st = S.settings()
    muhurat = st.get("muhurat_days", [])
    con.execute("DELETE FROM ref.trading_day")
    con.execute(f"""
        INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis, iso_week, month, is_stock_expiry)
        SELECT d, CASE WHEN d IN (SELECT unnest(?::DATE[])) THEN 'muhurat' ELSE 'regular' END,
               d NOT IN (SELECT unnest(?::DATE[])), strftime(d, '%G-W%V'), strftime(d, '%Y-%m'),
               d IN (SELECT DISTINCT xpry_dt FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp = 'STF')
        FROM (SELECT DISTINCT trad_dt AS d FROM raw.cash_bhavcopy_1d)""", [muhurat, muhurat])
    con.execute("""
        UPDATE ref.trading_day t SET day_seq = s.n
        FROM (SELECT trade_date, row_number() OVER (ORDER BY trade_date) AS n FROM ref.trading_day
              WHERE use_in_analysis) s
        WHERE s.trade_date = t.trade_date""")

    con.execute("DELETE FROM ref.fo_expiry")
    con.execute("""
        INSERT INTO ref.fo_expiry
        SELECT DISTINCT xpry_dt, CASE fin_instrm_tp WHEN 'STF' THEN 'stock' ELSE 'index' END, 'monthly'
        FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp IN ('STF', 'IDF') AND xpry_dt IS NOT NULL""")

    con.execute("DELETE FROM ref.lot_size")
    con.execute("""
        INSERT INTO ref.lot_size
        WITH near AS (
            SELECT trad_dt, tckr_symb, arg_min(new_brd_lot_qty, xpry_dt) AS lot
            FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp = 'STF' AND new_brd_lot_qty > 0 GROUP BY 1, 2),
        chg AS (SELECT *, lag(lot) OVER (PARTITION BY tckr_symb ORDER BY trad_dt) AS prev FROM near)
        SELECT tckr_symb, trad_dt, lot FROM chg WHERE prev IS NULL OR prev <> lot""")

    con.execute("DELETE FROM ref.index_info")
    con.execute("""
        INSERT INTO ref.index_info
        SELECT DISTINCT index_name,
          CASE WHEN index_name ILIKE '%VIX%' THEN 'volatility'
               WHEN index_name ILIKE '%G-Sec%' OR index_name ILIKE '%Bond%' OR index_name ILIKE '%SDL%'
                 OR index_name ILIKE '%T-Bill%' OR index_name ILIKE '%Gilt%' THEN 'debt'
               WHEN index_name IN ('Nifty 50','Nifty Next 50','Nifty 100','Nifty 200','Nifty 500','Nifty Midcap 50',
                 'Nifty Midcap 100','Nifty Midcap 150','Nifty Smallcap 50','Nifty Smallcap 100','Nifty Smallcap 250',
                 'Nifty MidSmallcap 400','Nifty LargeMidcap 250','Nifty Total Market','Nifty Microcap 250') THEN 'broad'
               WHEN index_name ILIKE 'Nifty Bank' OR index_name ILIKE 'Nifty IT' OR index_name ILIKE 'Nifty Auto'
                 OR index_name ILIKE 'Nifty Pharma' OR index_name ILIKE 'Nifty FMCG' OR index_name ILIKE 'Nifty Metal'
                 OR index_name ILIKE 'Nifty Realty' OR index_name ILIKE 'Nifty Energy' OR index_name ILIKE 'Nifty Media'
                 OR index_name ILIKE 'Nifty PSU Bank' OR index_name ILIKE 'Nifty Private Bank'
                 OR index_name ILIKE 'Nifty Financial Services' OR index_name ILIKE 'Nifty Healthcare Index'
                 OR index_name ILIKE 'Nifty Oil & Gas' OR index_name ILIKE 'Nifty Consumer Durables'
                 OR index_name ILIKE 'Nifty Chemicals' THEN 'sector'
               ELSE 'thematic' END, NULL
        FROM raw.index_close_1d""")

    # instruments: main-board cash symbols + Nifty 500 list + the app's sector map + F&O flag
    n500 = pd.read_csv(S.path("source_reference") / "ind_nifty500list.csv", dtype=str).rename(columns={
        "Company Name": "company", "Industry": "nse_industry", "Symbol": "symbol", "ISIN Code": "isin"})
    n500["symbol"] = n500["symbol"].str.strip().str.upper()
    smap = pd.DataFrame([{"symbol": symbol, "tv_symbol": symbol, "map_company": company,
                          "tv_sector": sector, "tv_industry": industry}
                         for symbol, (company, sector, industry) in reference().items()])
    codes = json.loads(S.path("app_config").read_text(encoding="utf-8")).get("sector_codes", {})
    cfg = json.loads(S.path("strategy_config").read_text(encoding="utf-8"))["universe"]
    con.register("_n500", n500)
    con.register("_smap", smap)
    con.register("_codes", pd.DataFrame({"tv_sector": list(codes), "sector_code": list(codes.values())}))
    con.execute("DELETE FROM ref.instrument")
    con.execute(f"""
        INSERT INTO ref.instrument
        WITH cash AS (
            SELECT tckr_symb AS symbol, arg_max(isin, trad_dt) AS isin, arg_max(fin_instrm_nm, trad_dt) AS company,
                   arg_max(scty_srs, trad_dt) AS series, min(trad_dt) AS first_seen, max(trad_dt) AS last_seen
            FROM raw.cash_bhavcopy_1d WHERE scty_srs IN {MAIN_SERIES} GROUP BY 1),
        last_day AS (SELECT max(trad_dt) AS d FROM raw.fo_bhavcopy_1d),
        fno AS (SELECT DISTINCT tckr_symb AS symbol FROM raw.fo_bhavcopy_1d
                WHERE fin_instrm_tp = 'STF' AND trad_dt = (SELECT d FROM last_day)),
        liq AS (
            SELECT tckr_symb AS symbol, arg_max(cls_pric, trad_dt) AS last_close, avg(ttl_tradg_vol) AS avg_vol
            FROM (SELECT *, row_number() OVER (PARTITION BY tckr_symb ORDER BY trad_dt DESC) AS rn
                  FROM raw.cash_bhavcopy_1d WHERE scty_srs IN {MAIN_SERIES}
                    AND trad_dt NOT IN (SELECT trade_date FROM ref.trading_day WHERE NOT use_in_analysis))
            WHERE rn <= {int(cfg['liquidity_window_days'])} GROUP BY 1)
        SELECT c.symbol, c.isin, coalesce(n.company, m.map_company, c.company), c.series,
               coalesce(m.tv_symbol, replace(c.symbol, '-', '_')), m.tv_sector, m.tv_industry, k.sector_code,
               n.nse_industry, n.symbol IS NOT NULL, f.symbol IS NOT NULL,
               (l.last_close < {float(cfg['min_close'])} OR l.avg_vol < {float(cfg['min_avg_volume_shares'])}),
               CASE WHEN l.last_close < {float(cfg['min_close'])} AND l.avg_vol < {float(cfg['min_avg_volume_shares'])}
                      THEN 'close below {cfg['min_close']} and average volume below {int(cfg['min_avg_volume_shares'])}'
                    WHEN l.last_close < {float(cfg['min_close'])} THEN 'close below {cfg['min_close']}'
                    WHEN l.avg_vol < {float(cfg['min_avg_volume_shares'])}
                      THEN 'average volume below {int(cfg['min_avg_volume_shares'])} shares' END,
               c.first_seen, c.last_seen
        FROM cash c
        LEFT JOIN _n500 n USING (symbol)
        LEFT JOIN _smap m USING (symbol)
        LEFT JOIN _codes k ON k.tv_sector = m.tv_sector
        LEFT JOIN fno f USING (symbol)
        LEFT JOIN liq l USING (symbol)""")
    for t in ("_n500", "_smap", "_codes"):
        con.unregister(t)


def build_clean(con) -> None:
    con.execute("DELETE FROM clean.stock_eod_1d")
    con.execute(f"""
        INSERT INTO clean.stock_eod_1d
        WITH c AS (
            SELECT *, row_number() OVER (PARTITION BY trad_dt, tckr_symb
                     ORDER BY CASE scty_srs WHEN 'EQ' THEN 0 WHEN 'BE' THEN 1 ELSE 2 END) AS rn
            FROM raw.cash_bhavcopy_1d WHERE scty_srs IN {MAIN_SERIES}),
        f AS (SELECT DISTINCT trad_dt, tckr_symb FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp = 'STF')
        SELECT c.trad_dt, c.tckr_symb, c.scty_srs, c.opn_pric, c.hgh_pric, c.lw_pric, c.cls_pric, c.last_pric,
               c.prvs_clsg_pric, coalesce(d.avg_price, c.ttl_trf_val / nullif(c.ttl_tradg_vol, 0)),
               c.ttl_tradg_vol, c.ttl_trf_val, c.ttl_nb_of_txs_exctd, d.deliv_qty, d.deliv_per,
               f.tckr_symb IS NOT NULL, 1
        FROM c
        LEFT JOIN raw.delivery_1d d ON d.date1 = c.trad_dt AND d.symbol = c.tckr_symb AND d.series = c.scty_srs
        LEFT JOIN f ON f.trad_dt = c.trad_dt AND f.tckr_symb = c.tckr_symb
        WHERE c.rn = 1""")

    con.execute("DELETE FROM clean.futures_1d")
    con.execute("""
        INSERT INTO clean.futures_1d
        SELECT trad_dt, tckr_symb, CASE fin_instrm_tp WHEN 'STF' THEN 'stock' ELSE 'index' END, xpry_dt,
               dense_rank() OVER (PARTITION BY trad_dt, tckr_symb ORDER BY xpry_dt),
               datediff('day', trad_dt, xpry_dt), new_brd_lot_qty,
               opn_pric, hgh_pric, lw_pric, cls_pric, sttlm_pric, undrlyg_pric,
               100.0 * (cls_pric / nullif(undrlyg_pric, 0) - 1),
               opn_intrst, chng_in_opn_intrst, ttl_tradg_vol * new_brd_lot_qty, ttl_trf_val, ttl_nb_of_txs_exctd
        FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp IN ('STF', 'IDF')""")

    con.execute("DELETE FROM clean.options_1d")
    con.execute("""
        INSERT OR IGNORE INTO clean.options_1d
        SELECT trad_dt, tckr_symb, CASE fin_instrm_tp WHEN 'STO' THEN 'stock' ELSE 'index' END, xpry_dt,
               dense_rank() OVER (PARTITION BY trad_dt, tckr_symb ORDER BY xpry_dt), strk_pric, optn_tp,
               cls_pric, sttlm_pric, undrlyg_pric, opn_intrst, chng_in_opn_intrst,
               ttl_tradg_vol * new_brd_lot_qty, ttl_trf_val, NULL
        FROM raw.fo_bhavcopy_1d WHERE fin_instrm_tp IN ('STO', 'IDO') AND optn_tp IN ('CE', 'PE')""")

    con.execute("DELETE FROM clean.fno_stock_1d")
    con.execute("""
        INSERT INTO clean.fno_stock_1d
        WITH fu AS (
            SELECT trade_date, underlying AS symbol,
                   max(lot_size) FILTER (WHERE expiry_rank = 1) AS lot_size,
                   sum(oi_shares) AS oi, sum(oi_shares) FILTER (WHERE expiry_rank = 1) AS oi1,
                   sum(oi_shares) FILTER (WHERE expiry_rank = 2) AS oi2,
                   sum(oi_shares) FILTER (WHERE expiry_rank >= 3) AS oi3,
                   sum(oi_change_shares) AS doi, sum(volume_shares) AS vol,
                   min(expiry_date) AS near_expiry,
                   max(close) FILTER (WHERE expiry_rank = 1) AS near_close,
                   max(basis_pct) FILTER (WHERE expiry_rank = 1) AS b1,
                   max(basis_pct) FILTER (WHERE expiry_rank = 2) AS b2
            FROM clean.futures_1d WHERE underlying_type = 'stock' GROUP BY 1, 2),
        op AS (
            SELECT trade_date, underlying AS symbol,
                   sum(oi_shares) FILTER (WHERE option_type = 'CE') AS call_oi,
                   sum(oi_shares) FILTER (WHERE option_type = 'PE') AS put_oi,
                   arg_max(strike, oi_shares) FILTER (WHERE option_type = 'CE' AND expiry_rank = 1) AS call_wall,
                   arg_max(strike, oi_shares) FILTER (WHERE option_type = 'PE' AND expiry_rank = 1) AS put_floor
            FROM clean.options_1d WHERE underlying_type = 'stock' GROUP BY 1, 2),
        mw AS (SELECT date AS trade_date, nse_symbol AS symbol, mwpl, future_equivalent_open_interest AS feoi,
                      limit_for_next_day FROM raw.combined_oi_mwpl_1d),
        bn AS (SELECT trade_date, symbol FROM raw.fo_ban_1d)
        SELECT fu.trade_date, fu.symbol, fu.lot_size, fu.oi, fu.oi1, fu.oi2, fu.oi3, fu.doi, fu.vol, fu.near_expiry,
               fu.near_close, fu.b1, fu.b2, 100.0 * (coalesce(fu.oi2, 0) + coalesce(fu.oi3, 0)) / nullif(fu.oi, 0),
               op.call_oi, op.put_oi, op.put_oi / nullif(op.call_oi, 0), op.call_wall, op.put_floor,
               mw.mwpl, mw.feoi, 100.0 * mw.feoi / nullif(mw.mwpl, 0), mw.limit_for_next_day,
               bn.symbol IS NOT NULL
        FROM fu
        LEFT JOIN op USING (trade_date, symbol)
        LEFT JOIN mw USING (trade_date, symbol)
        LEFT JOIN bn USING (trade_date, symbol)""")

    con.execute("DELETE FROM clean.index_eod_1d")
    con.execute("""
        INSERT INTO clean.index_eod_1d
        SELECT index_date, index_name, open_index_value, high_index_value, low_index_value, closing_index_value,
               points_change, change_pct, volume, turnover_rs_cr, pe, pb, div_yield FROM raw.index_close_1d""")

    con.execute("DELETE FROM clean.participant_position_1d")
    parts = ["future_index", "future_stock", "option_index_call", "option_index_put", "option_stock_call",
             "option_stock_put"]
    for measure, table in (("oi", "raw.participant_oi_1d"), ("volume", "raw.participant_vol_1d")):
        for p in parts:
            con.execute(f"""
                INSERT INTO clean.participant_position_1d
                SELECT trade_date, client_type, '{measure}', '{p}', {p}_long, {p}_short FROM {table}""")

    con.execute("DELETE FROM clean.fii_derivatives_1d")
    con.execute("""
        INSERT INTO clean.fii_derivatives_1d
        SELECT trade_date, lower(replace(trim(product), ' ', '_')), buy_contracts, buy_amt_cr, sell_contracts,
               sell_amt_cr, oi_contracts, oi_amt_cr FROM raw.fii_derivative_stats_1d""")

    con.execute("DELETE FROM clean.short_selling_1d")
    con.execute("""
        INSERT INTO clean.short_selling_1d
        SELECT trade_date, symbol_name, sum(quantity) FROM raw.short_selling_1d
        WHERE trade_date IS NOT NULL GROUP BY 1, 2""")

    con.execute("DELETE FROM clean.deal")
    con.execute("""
        INSERT INTO clean.deal
        SELECT DISTINCT deal_date, deal_type, symbol, client_name, upper(buy_sell), quantity, trade_price, remarks
        FROM raw.bulk_block_deals WHERE deal_date IS NOT NULL""")


def checks(con) -> list[str]:
    """Cross-file checks after the build, written to meta.data_check (load_id NULL = a build check)."""
    out = []
    con.execute("DELETE FROM meta.data_check WHERE load_id IS NULL AND check_name LIKE 'build_%'")
    rows = con.execute("""
        SELECT t.trade_date,
               (SELECT count(*) FROM clean.stock_eod_1d e WHERE e.trade_date = t.trade_date) AS stocks,
               (SELECT count(*) FROM clean.stock_eod_1d e WHERE e.trade_date = t.trade_date AND e.delivery_qty IS NULL
                  AND e.series = 'EQ') AS eq_no_deliv,
               (SELECT count(*) FROM clean.fno_stock_1d f WHERE f.trade_date = t.trade_date) AS fno,
               (SELECT count(*) FROM clean.fno_stock_1d f WHERE f.trade_date = t.trade_date AND f.mwpl_shares IS NULL) AS no_mwpl,
               (SELECT count(*) FROM clean.index_eod_1d i WHERE i.trade_date = t.trade_date) AS idx
        FROM ref.trading_day t ORDER BY 1""").fetchall()
    med = sorted(r[1] for r in rows)[len(rows) // 2] if rows else 0
    for d, stocks, nodel, fno, nomw, idx in rows:
        if stocks < 0.9 * med:
            out.append(f"{d}: only {stocks} stocks (usual {med})")
            con.execute("INSERT INTO meta.data_check (trade_date, check_name, severity, detail) VALUES (?, ?, 'warn', ?)",
                        [d, "build_few_stocks", f"{stocks} stocks, usual {med}"])
        if nomw:
            con.execute("INSERT INTO meta.data_check (trade_date, check_name, severity, detail) VALUES (?, ?, 'info', ?)",
                        [d, "build_fno_without_mwpl", f"{nomw} of {fno} F&O stocks have no MWPL row"])
        if idx == 0:
            out.append(f"{d}: no index closes")
            con.execute("INSERT INTO meta.data_check (trade_date, check_name, severity, detail) VALUES (?, ?, 'error', ?)",
                        [d, "build_no_index", "no index rows"])
    # A split or bonus the register does not know: the strategy would read it as a price crash (nse/adjust.py).
    for symbol, d, previous, stored in adjust.unexplained(con):
        detail = (f"{symbol}: NSE previous close {previous:g} vs stored close {stored:g}; add the corporate action to "
                  f"{adjust.REGISTER.name} if it is a split or bonus")
        out.append(f"{d}: {detail}")
        con.execute("INSERT INTO meta.data_check (trade_date, check_name, severity, detail) VALUES (?, ?, 'warn', ?)",
                    [d, "build_unregistered_adjustment", detail])
    # A move beyond 25% the register does not record: the price kernel blocks it, and every return window across
    # it, until it is recorded (market_pulse/price_kernel.py).
    for symbol, d, move in adjust.unrecorded_moves(con):
        detail = (f"{symbol}: {100 * move:+.1f}% with no register entry, so its return windows are blocked; add a "
                  f"verified_extreme (a real move) or a share_count (a split or bonus) to {adjust.REGISTER.name}")
        out.append(f"{d}: {detail}")
        con.execute("INSERT INTO meta.data_check (trade_date, check_name, severity, detail) VALUES (?, ?, 'warn', ?)",
                    [d, "build_unrecorded_move", detail])
    return out

