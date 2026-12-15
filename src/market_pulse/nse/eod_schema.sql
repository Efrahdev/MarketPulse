-- =====================================================================================
-- Market Pulse master database (DuckDB)            file: 3_database\market_pulse.duckdb
-- Schema version 1, 29 Nov 2026
--
-- Six shelves (DuckDB "schemas"). Data only flows downwards:
--   meta   bookkeeping: which file was loaded when, and what the checks found
--   ref    facts that rarely change: trading days, stocks, sectors, indices, metric list
--   raw    every NSE file exactly as published (same columns, lower_snake names)
--   clean  one tidy row per stock per day (and per stock per candle for intraday)
--   sig    calculated signals. Rebuilt from clean at any time, so they can change freely
--   feed   ready-made views that Market Pulse reads
--
-- Naming: tables are <shelf>.<what>_<interval>, interval = 1d (daily), 1w, 1m, or none.
-- Units:  quantities in SHARES (never contracts), money in RUPEES unless the column says _cr,
--         percentages as plain numbers (12.5 means 12.5%).
-- Keys:   symbol = the NSE symbol (M&M, BAJAJ-AUTO). TradingView names live in ref.instrument.
-- This file is safe to run again: everything is CREATE ... IF NOT EXISTS.
-- =====================================================================================

CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS ref;
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS clean;
CREATE SCHEMA IF NOT EXISTS sig;
CREATE SCHEMA IF NOT EXISTS feed;

-- =====================================================================================
-- META
-- =====================================================================================
CREATE TABLE IF NOT EXISTS meta.schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TIMESTAMP DEFAULT current_timestamp,
    note        VARCHAR
);

CREATE SEQUENCE IF NOT EXISTS meta.load_id_seq;
CREATE TABLE IF NOT EXISTS meta.file_load (          -- one row per file the pipeline reads
    load_id      BIGINT PRIMARY KEY DEFAULT nextval('meta.load_id_seq'),
    source       VARCHAR NOT NULL,                   -- cash_bhavcopy, fo_bhavcopy, delivery, intraday_scan ...
    file_name    VARCHAR NOT NULL,
    file_path    VARCHAR,                            -- where the original sits in 1_source_data
    file_sha256  VARCHAR NOT NULL,                   -- the same bytes twice = a duplicate, skipped
    data_date    DATE,                               -- the trading day INSIDE the file (not the name)
    row_count    BIGINT,
    status       VARCHAR NOT NULL,                   -- loaded | duplicate | failed | replaced
    message      VARCHAR,
    loaded_at    TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS meta.data_check (         -- what the validation found, so nothing fails silently
    load_id      BIGINT,
    trade_date   DATE,
    symbol       VARCHAR,
    check_name   VARCHAR NOT NULL,                   -- e.g. date_inside_file_differs, negative_volume
    severity     VARCHAR NOT NULL,                   -- info | warn | error
    detail       VARCHAR,
    checked_at   TIMESTAMP DEFAULT current_timestamp
);

-- =====================================================================================
-- REF  (reference facts)
-- =====================================================================================
CREATE TABLE IF NOT EXISTS ref.trading_day (
    trade_date       DATE PRIMARY KEY,
    session_type     VARCHAR NOT NULL DEFAULT 'regular',   -- regular | muhurat
    use_in_analysis  BOOLEAN NOT NULL DEFAULT TRUE,        -- FALSE for muhurat (8 Nov 2026)
    day_seq          INTEGER,                              -- 1, 2, 3 ... over analysis days only
    iso_week         VARCHAR,                              -- 2026-W47
    month            VARCHAR,                              -- 2026-11
    is_stock_expiry  BOOLEAN DEFAULT FALSE                 -- a stock F&O monthly expiry day
);

CREATE TABLE IF NOT EXISTS ref.instrument (           -- one row per stock (cash or F&O)
    symbol            VARCHAR PRIMARY KEY,               -- NSE symbol
    isin              VARCHAR,
    company           VARCHAR,
    series            VARCHAR,                           -- EQ, BE ...
    tv_symbol         VARCHAR,                           -- TradingView name (M&M, BAJAJ_AUTO)
    tv_sector         VARCHAR,                           -- the sector Market Pulse uses
    tv_industry       VARCHAR,
    sector_code       VARCHAR,                           -- FIN, IT, PHRM ... (from the app's config)
    nse_industry      VARCHAR,                           -- from the Nifty 500 list
    is_nifty500       BOOLEAN DEFAULT FALSE,
    is_fno            BOOLEAN DEFAULT FALSE,
    excluded          BOOLEAN DEFAULT FALSE,             -- close < 50 or average volume < 1 lakh
    exclusion_reason  VARCHAR,
    first_seen        DATE,
    last_seen         DATE
);

CREATE TABLE IF NOT EXISTS ref.symbol_change (        -- e.g. ICICIPRULI became ICICILIFE
    old_symbol      VARCHAR NOT NULL,
    new_symbol      VARCHAR NOT NULL,
    effective_date  DATE NOT NULL,
    PRIMARY KEY (old_symbol, effective_date)
);

CREATE TABLE IF NOT EXISTS ref.corporate_action (     -- splits, bonuses, dividends (for price adjustment)
    symbol          VARCHAR NOT NULL,
    ex_date         DATE NOT NULL,
    action_type     VARCHAR NOT NULL,                  -- split | bonus | dividend | rights | other
    price_factor    DOUBLE,                            -- multiply older prices by this (1 = no change)
    qty_factor      DOUBLE,                            -- multiply older quantities by this
    detail          VARCHAR,
    PRIMARY KEY (symbol, ex_date, action_type)
);

CREATE TABLE IF NOT EXISTS ref.lot_size (             -- F&O lot size over time (from the F&O bhavcopy)
    symbol          VARCHAR NOT NULL,
    effective_from  DATE NOT NULL,
    lot_size        INTEGER NOT NULL,
    PRIMARY KEY (symbol, effective_from)
);

CREATE TABLE IF NOT EXISTS ref.fo_expiry (
    expiry_date      DATE NOT NULL,
    underlying_type  VARCHAR NOT NULL,                 -- stock | index
    expiry_kind      VARCHAR,                          -- monthly | weekly
    PRIMARY KEY (expiry_date, underlying_type)
);

CREATE TABLE IF NOT EXISTS ref.index_info (
    index_name   VARCHAR PRIMARY KEY,                  -- exactly as NSE writes it: 'Nifty 50', 'Nifty IT'
    category     VARCHAR,                              -- broad | sector | thematic | strategy | volatility | debt
    short_code   VARCHAR
);

CREATE TABLE IF NOT EXISTS ref.sector_benchmark (     -- optional: which NSE index stands for a TradingView sector
    tv_sector    VARCHAR PRIMARY KEY,
    index_name   VARCHAR NOT NULL
);

-- The list of intraday screener columns. A NEW column in your screener = one new row here.
-- No table has to change, which keeps the intraday side flexible.
CREATE TABLE IF NOT EXISTS ref.intraday_metric (
    metric_key   VARCHAR PRIMARY KEY,                  -- price_pct, oi_pct, rvol_pct ...
    label        VARCHAR NOT NULL,                     -- the column heading in the screener file
    kind         VARCHAR NOT NULL,                     -- pct | rvol | avg | count | flag | number | text
    aliases      VARCHAR[],                            -- other headings that mean the same column
    description  VARCHAR,
    sort_order   INTEGER DEFAULT 1000,
    active       BOOLEAN DEFAULT TRUE,
    added_on     DATE DEFAULT current_date
);

-- =====================================================================================
-- RAW  (exactly as published; one row per file row, plus the load_id it came from)
-- =====================================================================================
-- Cash and F&O bhavcopy share NSE's UDiFF layout.
-- Checked on 20 Nov 2026: in the F&O file opn_intrst is in SHARES (a multiple of the lot size),
-- but ttl_tradg_vol is in CONTRACTS (ttl_trf_val / ttl_tradg_vol / price = lot size).
-- So clean.futures_1d.volume_shares = ttl_tradg_vol x new_brd_lot_qty.
-- Delivery file: deliv_qty and deliv_per are '-' for BE and BZ series (trade-for-trade), stored as NULL.
CREATE TABLE IF NOT EXISTS raw.cash_bhavcopy_1d (
    load_id BIGINT, trad_dt DATE, biz_dt DATE, sgmt VARCHAR, src VARCHAR, fin_instrm_tp VARCHAR,
    fin_instrm_id BIGINT, isin VARCHAR, tckr_symb VARCHAR, scty_srs VARCHAR, xpry_dt DATE,
    fininstrm_actl_xpry_dt DATE, strk_pric DOUBLE, optn_tp VARCHAR, fin_instrm_nm VARCHAR,
    opn_pric DOUBLE, hgh_pric DOUBLE, lw_pric DOUBLE, cls_pric DOUBLE, last_pric DOUBLE,
    prvs_clsg_pric DOUBLE, undrlyg_pric DOUBLE, sttlm_pric DOUBLE, opn_intrst BIGINT,
    chng_in_opn_intrst BIGINT, ttl_tradg_vol BIGINT, ttl_trf_val DOUBLE, ttl_nb_of_txs_exctd BIGINT,
    ssn_id VARCHAR, new_brd_lot_qty BIGINT, rmks VARCHAR, rsvd1 VARCHAR, rsvd2 VARCHAR, rsvd3 VARCHAR,
    rsvd4 VARCHAR,
    PRIMARY KEY (trad_dt, fin_instrm_id, scty_srs)
);

CREATE TABLE IF NOT EXISTS raw.fo_bhavcopy_1d (
    load_id BIGINT, trad_dt DATE, biz_dt DATE, sgmt VARCHAR, src VARCHAR, fin_instrm_tp VARCHAR,
    fin_instrm_id BIGINT, isin VARCHAR, tckr_symb VARCHAR, scty_srs VARCHAR, xpry_dt DATE,
    fininstrm_actl_xpry_dt DATE, strk_pric DOUBLE, optn_tp VARCHAR, fin_instrm_nm VARCHAR,
    opn_pric DOUBLE, hgh_pric DOUBLE, lw_pric DOUBLE, cls_pric DOUBLE, last_pric DOUBLE,
    prvs_clsg_pric DOUBLE, undrlyg_pric DOUBLE, sttlm_pric DOUBLE, opn_intrst BIGINT,
    chng_in_opn_intrst BIGINT, ttl_tradg_vol BIGINT, ttl_trf_val DOUBLE, ttl_nb_of_txs_exctd BIGINT,
    ssn_id VARCHAR, new_brd_lot_qty BIGINT, rmks VARCHAR, rsvd1 VARCHAR, rsvd2 VARCHAR, rsvd3 VARCHAR,
    rsvd4 VARCHAR,
    PRIMARY KEY (trad_dt, fin_instrm_id)
);

CREATE TABLE IF NOT EXISTS raw.delivery_1d (           -- sec_bhavdata_full_DDMMYYYY.csv
    load_id BIGINT, symbol VARCHAR, series VARCHAR, date1 DATE, prev_close DOUBLE, open_price DOUBLE,
    high_price DOUBLE, low_price DOUBLE, last_price DOUBLE, close_price DOUBLE, avg_price DOUBLE,
    ttl_trd_qnty BIGINT, turnover_lacs DOUBLE, no_of_trades BIGINT,
    deliv_qty BIGINT, deliv_per DOUBLE,                -- '-' in the file becomes NULL
    PRIMARY KEY (date1, symbol, series)
);

CREATE TABLE IF NOT EXISTS raw.combined_oi_mwpl_1d (   -- combineoi_DDMMYYYY.zip
    load_id BIGINT, date DATE, isin VARCHAR, scrip_name VARCHAR, nse_symbol VARCHAR,
    mwpl BIGINT, open_interest BIGINT, future_equivalent_open_interest DOUBLE,
    limit_for_next_day VARCHAR,                        -- a number, or 'No Fresh Positions'
    PRIMARY KEY (date, nse_symbol)
);

CREATE TABLE IF NOT EXISTS raw.fo_ban_1d (             -- fo_secban_DDMMYYYY.csv
    load_id BIGINT, trade_date DATE, serial_no INTEGER, symbol VARCHAR,
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS raw.participant_oi_1d (     -- fao_participant_oi_DDMMYYYY.csv (contracts)
    load_id BIGINT, trade_date DATE, client_type VARCHAR,
    future_index_long BIGINT, future_index_short BIGINT, future_stock_long BIGINT, future_stock_short BIGINT,
    option_index_call_long BIGINT, option_index_put_long BIGINT, option_index_call_short BIGINT,
    option_index_put_short BIGINT, option_stock_call_long BIGINT, option_stock_put_long BIGINT,
    option_stock_call_short BIGINT, option_stock_put_short BIGINT,
    total_long_contracts BIGINT, total_short_contracts BIGINT,
    PRIMARY KEY (trade_date, client_type)
);

CREATE TABLE IF NOT EXISTS raw.participant_vol_1d (    -- fao_participant_vol_DDMMYYYY.csv (contracts)
    load_id BIGINT, trade_date DATE, client_type VARCHAR,
    future_index_long BIGINT, future_index_short BIGINT, future_stock_long BIGINT, future_stock_short BIGINT,
    option_index_call_long BIGINT, option_index_put_long BIGINT, option_index_call_short BIGINT,
    option_index_put_short BIGINT, option_stock_call_long BIGINT, option_stock_put_long BIGINT,
    option_stock_call_short BIGINT, option_stock_put_short BIGINT,
    total_long_contracts BIGINT, total_short_contracts BIGINT,
    PRIMARY KEY (trade_date, client_type)
);

CREATE TABLE IF NOT EXISTS raw.fii_derivative_stats_1d (  -- fii_stats_DD-Mon-YYYY.xls
    load_id BIGINT, trade_date DATE, product VARCHAR,      -- 'INDEX FUTURES', 'STOCK OPTIONS' ...
    buy_contracts BIGINT, buy_amt_cr DOUBLE, sell_contracts BIGINT, sell_amt_cr DOUBLE,
    oi_contracts BIGINT, oi_amt_cr DOUBLE,
    PRIMARY KEY (trade_date, product)
);

CREATE TABLE IF NOT EXISTS raw.short_selling_1d (     -- shortselling_DDMMYYYY.csv: the file of day D
    load_id BIGINT, file_date DATE,                    -- lists the trades of the day BEFORE D
    security_name VARCHAR, symbol_name VARCHAR, trade_date DATE, quantity BIGINT,
    PRIMARY KEY (trade_date, symbol_name)
);

CREATE TABLE IF NOT EXISTS raw.index_close_1d (       -- ind_close_all_DDMMYYYY.csv (includes India VIX)
    load_id BIGINT, index_name VARCHAR, index_date DATE, open_index_value DOUBLE,
    high_index_value DOUBLE, low_index_value DOUBLE, closing_index_value DOUBLE, points_change DOUBLE,
    change_pct DOUBLE, volume BIGINT, turnover_rs_cr DOUBLE, pe DOUBLE, pb DOUBLE, div_yield DOUBLE,
    PRIMARY KEY (index_date, index_name)
);

CREATE TABLE IF NOT EXISTS raw.bulk_block_deals (     -- downloaded by hand from the NSE website
    load_id BIGINT, deal_date DATE, deal_type VARCHAR,  -- bulk | block
    symbol VARCHAR, security_name VARCHAR, client_name VARCHAR, buy_sell VARCHAR,
    quantity BIGINT, trade_price DOUBLE, remarks VARCHAR
);

CREATE TABLE IF NOT EXISTS raw.intraday_file (        -- your TradingView screener export, kept word for word
    load_id      BIGINT PRIMARY KEY,
    file_name    VARCHAR,
    file_text    VARCHAR NOT NULL                      -- so it can be re-read later with new rules
);

-- =====================================================================================
-- CLEAN  (tidy, one meaning per column, shares and rupees)
-- =====================================================================================
CREATE TABLE IF NOT EXISTS clean.stock_eod_1d (       -- cash bhavcopy + delivery, one row per stock per day
    trade_date    DATE NOT NULL,
    symbol        VARCHAR NOT NULL,
    series        VARCHAR,
    open          DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, last DOUBLE, prev_close DOUBLE,
    vwap          DOUBLE,                              -- NSE's average traded price for the day
    volume        BIGINT,                              -- shares traded
    turnover_rs   DOUBLE,
    trades        BIGINT,
    delivery_qty  BIGINT,                              -- shares delivered
    delivery_pct  DOUBLE,
    is_fno        BOOLEAN,                             -- had stock futures that day
    adj_factor    DOUBLE DEFAULT 1,                    -- for splits and bonuses (1 = none)
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS clean.futures_1d (         -- every futures contract, stock and index
    trade_date        DATE NOT NULL,
    underlying        VARCHAR NOT NULL,
    underlying_type   VARCHAR NOT NULL,                -- stock | index
    expiry_date       DATE NOT NULL,
    expiry_rank       TINYINT,                         -- 1 = near month, 2 = next, 3 = far
    days_to_expiry    INTEGER,
    lot_size          INTEGER,
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    settle_price      DOUBLE,
    underlying_close  DOUBLE,
    basis_pct         DOUBLE,                          -- (futures close / spot close - 1) x 100
    oi_shares         BIGINT,
    oi_change_shares  BIGINT,
    volume_shares     BIGINT,
    turnover_rs       DOUBLE,
    trades            BIGINT,
    PRIMARY KEY (trade_date, underlying, expiry_date)
);

CREATE TABLE IF NOT EXISTS clean.options_1d (         -- every option strike, stock and index
    trade_date        DATE NOT NULL,
    underlying        VARCHAR NOT NULL,
    underlying_type   VARCHAR NOT NULL,
    expiry_date       DATE NOT NULL,
    expiry_rank       TINYINT,
    strike            DOUBLE NOT NULL,
    option_type       VARCHAR NOT NULL,                -- CE | PE
    close             DOUBLE,
    settle_price      DOUBLE,
    underlying_close  DOUBLE,
    oi_shares         BIGINT,
    oi_change_shares  BIGINT,
    volume_shares     BIGINT,
    turnover_rs       DOUBLE,
    iv_pct            DOUBLE,                          -- implied volatility, worked out later (not in NSE's file)
    PRIMARY KEY (trade_date, underlying, expiry_date, strike, option_type)
);

CREATE TABLE IF NOT EXISTS clean.fno_stock_1d (       -- one row per F&O stock per day: the F&O picture in one place
    trade_date            DATE NOT NULL,
    symbol                VARCHAR NOT NULL,
    lot_size              INTEGER,
    fut_oi_shares         BIGINT,                      -- all expiries added together
    fut_oi_near_shares    BIGINT,
    fut_oi_next_shares    BIGINT,
    fut_oi_far_shares     BIGINT,
    fut_oi_change_shares  BIGINT,
    fut_volume_shares     BIGINT,
    near_expiry           DATE,
    near_close            DOUBLE,
    near_basis_pct        DOUBLE,
    next_basis_pct        DOUBLE,
    rollover_pct          DOUBLE,                      -- (next + far OI) / all OI x 100
    call_oi_shares        BIGINT,
    put_oi_shares         BIGINT,
    pcr_oi                DOUBLE,                      -- put OI / call OI
    top_call_oi_strike    DOUBLE,                      -- the call "wall", near expiry
    top_put_oi_strike     DOUBLE,                      -- the put "floor", near expiry
    mwpl_shares           BIGINT,
    combined_oi_shares    DOUBLE,                      -- NSE's futures-equivalent OI
    mwpl_used_pct         DOUBLE,                      -- how crowded: combined OI / MWPL x 100
    limit_next_day        VARCHAR,
    in_ban                BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS clean.index_eod_1d (
    trade_date   DATE NOT NULL,
    index_name   VARCHAR NOT NULL,
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    change_pts   DOUBLE, change_pct DOUBLE,
    volume       BIGINT, turnover_cr DOUBLE,
    pe DOUBLE, pb DOUBLE, div_yield DOUBLE,
    PRIMARY KEY (trade_date, index_name)
);

CREATE TABLE IF NOT EXISTS clean.participant_position_1d (   -- long format: easy to add new kinds later
    trade_date        DATE NOT NULL,
    participant       VARCHAR NOT NULL,                -- Client | DII | FII | Pro | TOTAL
    measure           VARCHAR NOT NULL,                -- oi | volume
    instrument        VARCHAR NOT NULL,                -- future_index, future_stock, option_index_call ...
    long_contracts    BIGINT,
    short_contracts   BIGINT,
    PRIMARY KEY (trade_date, participant, measure, instrument)
);

CREATE TABLE IF NOT EXISTS clean.fii_derivatives_1d (
    trade_date      DATE NOT NULL,
    product         VARCHAR NOT NULL,                  -- index_futures, nifty_futures, stock_futures ...
    buy_contracts   BIGINT, buy_cr DOUBLE,
    sell_contracts  BIGINT, sell_cr DOUBLE,
    oi_contracts    BIGINT, oi_cr DOUBLE,
    PRIMARY KEY (trade_date, product)
);

CREATE TABLE IF NOT EXISTS clean.short_selling_1d (
    trade_date   DATE NOT NULL,                        -- the day the shares were sold short
    symbol       VARCHAR NOT NULL,
    qty_shares   BIGINT,
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS clean.deal (
    deal_date    DATE NOT NULL,
    deal_type    VARCHAR NOT NULL,                     -- bulk | block
    symbol       VARCHAR NOT NULL,
    client_name  VARCHAR,
    side         VARCHAR,                              -- BUY | SELL
    qty_shares   BIGINT,
    price        DOUBLE,
    remarks      VARCHAR
);

-- Intraday, flexible by design: one header row per scan, then one row per stock per metric.
-- Any interval works (5, 15, 30, 75 minutes). New screener columns need no table change.
CREATE SEQUENCE IF NOT EXISTS clean.scan_id_seq;
CREATE TABLE IF NOT EXISTS clean.intraday_scan (
    scan_id        BIGINT PRIMARY KEY DEFAULT nextval('clean.scan_id_seq'),
    trade_date     DATE NOT NULL,
    candle_start   TIME NOT NULL,                      -- India time
    timeframe_min  INTEGER NOT NULL,                   -- 5 | 15 | 30 | 75 ...
    scan_code      VARCHAR,                            -- Screener 2's Scan ID, e.g. 261127091515
    dataset        VARCHAR NOT NULL DEFAULT 'live',    -- live | demo
    load_id        BIGINT,
    row_count      INTEGER,
    UNIQUE (dataset, trade_date, timeframe_min, candle_start)
);

CREATE TABLE IF NOT EXISTS clean.intraday_value (
    scan_id     BIGINT NOT NULL,
    symbol      VARCHAR NOT NULL,                      -- NSE symbol
    metric_key  VARCHAR NOT NULL,                      -- see ref.intraday_metric
    value       DOUBLE,                                -- NULL = blank cell, never 0
    value_text  VARCHAR,                               -- the cell as written
    PRIMARY KEY (scan_id, symbol, metric_key)
);
ALTER TABLE clean.intraday_scan ADD COLUMN IF NOT EXISTS source_snapshot_id BIGINT;

-- Weekly and monthly views of the daily table (always in step with it, no copy kept).
CREATE OR REPLACE VIEW clean.stock_eod_1w AS
SELECT symbol,
       strftime(trade_date, '%G-W%V')            AS iso_week,
       min(trade_date)                            AS first_day,
       max(trade_date)                            AS last_day,
       arg_min(open, trade_date)                  AS open,
       max(high)                                  AS high,
       min(low)                                   AS low,
       arg_max(close, trade_date)                 AS close,
       sum(volume)                                AS volume,
       sum(turnover_rs)                           AS turnover_rs,
       sum(turnover_rs) / nullif(sum(volume), 0)  AS vwap,
       sum(delivery_qty)                          AS delivery_qty,
       100.0 * sum(delivery_qty) / nullif(sum(volume), 0) AS delivery_pct,
       count(*)                                   AS days
FROM clean.stock_eod_1d e
JOIN ref.trading_day t USING (trade_date)
WHERE t.use_in_analysis
GROUP BY symbol, strftime(trade_date, '%G-W%V');

CREATE OR REPLACE VIEW clean.stock_eod_1m AS
SELECT symbol,
       strftime(trade_date, '%Y-%m')              AS month,
       min(trade_date)                            AS first_day,
       max(trade_date)                            AS last_day,
       arg_min(open, trade_date)                  AS open,
       max(high)                                  AS high,
       min(low)                                   AS low,
       arg_max(close, trade_date)                 AS close,
       sum(volume)                                AS volume,
       sum(turnover_rs)                           AS turnover_rs,
       sum(turnover_rs) / nullif(sum(volume), 0)  AS vwap,
       sum(delivery_qty)                          AS delivery_qty,
       100.0 * sum(delivery_qty) / nullif(sum(volume), 0) AS delivery_pct,
       count(*)                                   AS days
FROM clean.stock_eod_1d e
JOIN ref.trading_day t USING (trade_date)
WHERE t.use_in_analysis
GROUP BY symbol, strftime(trade_date, '%Y-%m');

-- =====================================================================================
-- SIG  (calculated signals, one row per stock per day unless stated)
-- Look-back windows: 5, 10, 20, 40 and 60 trading days. 60 is the maximum for now.
-- These tables are rebuilt from CLEAN by the signals step, so columns can be added freely.
-- =====================================================================================
CREATE TABLE IF NOT EXISTS sig.stock_price_1d (       -- trend, momentum, the "coil"
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    ret_1d_pct DOUBLE, ret_5d_pct DOUBLE, ret_10d_pct DOUBLE, ret_20d_pct DOUBLE,
    ret_40d_pct DOUBLE, ret_60d_pct DOUBLE,
    sma_10 DOUBLE, sma_20 DOUBLE, sma_40 DOUBLE, sma_50 DOUBLE,
    ema_9 DOUBLE, ema_21 DOUBLE,
    close_vs_sma20_pct DOUBLE, close_vs_sma50_pct DOUBLE,
    rsi_14 DOUBLE,
    atr_14 DOUBLE, atr_14_pct DOUBLE,                  -- average daily swing, and as % of price
    atr_pct_rank_60d DOUBLE,                           -- 0 = the calmest in 60 days (a tight coil)
    close_location DOUBLE,                             -- where the close sits in the day's range, 0 to 1
    high_20d DOUBLE, low_20d DOUBLE, high_60d DOUBLE, low_60d DOUBLE,
    dist_to_high_60d_pct DOUBLE,
    inside_day BOOLEAN, inside_week BOOLEAN,
    gap_pct DOUBLE,
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS sig.stock_volume_delivery_1d (   -- absorption, accumulation, distribution
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    vol_avg_5 DOUBLE, vol_avg_10 DOUBLE, vol_avg_20 DOUBLE, vol_avg_40 DOUBLE, vol_avg_60 DOUBLE,
    rvol_20 DOUBLE,                                    -- today's volume / 20-day average
    deliv_qty_avg_5 DOUBLE, deliv_qty_avg_10 DOUBLE, deliv_qty_avg_20 DOUBLE,
    deliv_qty_avg_40 DOUBLE, deliv_qty_avg_60 DOUBLE,
    deliv_qty_median_20 DOUBLE, deliv_qty_median_40 DOUBLE, deliv_qty_median_60 DOUBLE,
    deliv_pct_avg_20 DOUBLE, deliv_pct_avg_40 DOUBLE, deliv_pct_avg_60 DOUBLE,
    deliv_rvol_20 DOUBLE, deliv_rvol_40 DOUBLE,        -- delivered qty / max(mean, median): Market Pulse's rule
    excess_deliv_qty DOUBLE,                           -- delivery above its 20-day median
    excess_deliv_cum_20 DOUBLE, excess_deliv_cum_60 DOUBLE,
    effort_vs_result DOUBLE,                           -- volume effort against price progress
    up_down_vol_ratio_20 DOUBLE,
    deliv_on_up_days_20 DOUBLE, deliv_on_down_days_20 DOUBLE,
    dry_up BOOLEAN,                                    -- down day on very low volume and delivery
    accum_dist_score DOUBLE,                           -- -100 (distribution) to +100 (accumulation)
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS sig.stock_oi_1d (          -- sponsorship from futures and options
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    buildup VARCHAR,                                   -- price_up_oi_up | price_down_oi_up | price_up_oi_down | price_down_oi_down
    price_up_oi_up_days_20 INTEGER, price_down_oi_up_days_20 INTEGER,
    price_up_oi_down_days_20 INTEGER, price_down_oi_down_days_20 INTEGER,
    oi_chg_1d_pct DOUBLE, oi_chg_5d_pct DOUBLE, oi_chg_20d_pct DOUBLE,
    oi_rank_60d DOUBLE,                                -- 100 = the highest OI in 60 days
    holding_intensity_10 DOUBLE,                       -- OI change / futures volume over 10 days
    basis_rank_60d DOUBLE,
    next_month_oi_share_pct DOUBLE,
    rollover_vs_usual DOUBLE,
    mwpl_used_pct DOUBLE,
    pcr_oi DOUBLE,
    call_wall_change DOUBLE, put_floor_change DOUBLE,  -- did the walls step up or down
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS sig.stock_relative_1d (    -- the stock against the crowd (market_pulse/relative_strength.py)
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    rs_market_5 DOUBLE,                                -- 100 x 5-session log return minus the equal-weight F&O market
    rs_market_20 DOUBLE,
    rs_market_60 DOUBLE,
    rs_peer_20 DOUBLE,                                 -- against leave-one-out industry (else sector) peers
    rs_new_high_60d BOOLEAN,                           -- the RS line at a 60-session high
    red_day_resilience_60d DOUBLE,                     -- share of market down days (< -1%) the stock beat the market
    corr_peer_20d DOUBLE,
    rs_rank_all DOUBLE, rs_rank_sector DOUBLE,         -- percentiles of rs_market_20 among F&O stocks
    PRIMARY KEY (trade_date, symbol)
);
-- 14 Dec 2026 (tracker item 13): one RS kernel; the Nifty-ratio and sector-median columns are gone.
ALTER TABLE sig.stock_relative_1d ADD COLUMN IF NOT EXISTS rs_market_5 DOUBLE;
ALTER TABLE sig.stock_relative_1d ADD COLUMN IF NOT EXISTS rs_market_20 DOUBLE;
ALTER TABLE sig.stock_relative_1d ADD COLUMN IF NOT EXISTS rs_market_60 DOUBLE;
ALTER TABLE sig.stock_relative_1d ADD COLUMN IF NOT EXISTS rs_peer_20 DOUBLE;
ALTER TABLE sig.stock_relative_1d ADD COLUMN IF NOT EXISTS corr_peer_20d DOUBLE;

CREATE TABLE IF NOT EXISTS sig.stock_scorecard_1d (   -- the four ingredients and the phase
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    energy_score DOUBLE,                               -- 0 to 100: the spring is coiled
    absorption_score DOUBLE,                           -- supply being soaked up
    sponsorship_score DOUBLE,                          -- strong hands building
    ignition_score DOUBLE,                             -- the trigger
    direction VARCHAR,                                 -- up | down | none
    phase VARCHAR,                                     -- base | shakeout | ignition | markup | distribution | markdown
    ingredients_agreeing INTEGER,
    calc_version VARCHAR,
    PRIMARY KEY (trade_date, symbol)
);

CREATE TABLE IF NOT EXISTS sig.sector_1d (            -- one row per TradingView sector per day
    trade_date DATE NOT NULL, tv_sector VARCHAR NOT NULL,
    stocks INTEGER, median_ret_1d_pct DOUBLE, median_ret_20d_pct DOUBLE,
    breadth_up_pct DOUBLE, above_sma20_pct DOUBLE,
    median_deliv_rvol_20 DOUBLE, net_oi_chg_pct DOUBLE,
    rs_market_20 DOUBLE, rs_rank DOUBLE,               -- the sector's equal-weight return against the market (100 x log)
    PRIMARY KEY (trade_date, tv_sector)
);
ALTER TABLE sig.sector_1d ADD COLUMN IF NOT EXISTS rs_market_20 DOUBLE;

CREATE TABLE IF NOT EXISTS sig.market_1d (            -- the tide
    trade_date DATE PRIMARY KEY,
    nifty_close DOUBLE, nifty_ret_pct DOUBLE, india_vix DOUBLE,
    advances INTEGER, declines INTEGER,
    above_sma20_pct DOUBLE, above_sma50_pct DOUBLE,
    new_high_20d INTEGER, new_low_20d INTEGER,
    fii_index_fut_net_long_pct DOUBLE,                 -- FII index futures longs / (longs + shorts)
    client_index_fut_net_long_pct DOUBLE,
    pro_index_fut_net_long_pct DOUBLE,
    fno_stocks_in_ban INTEGER
);

-- Intraday signals turned into daily evidence (from the scans, once you have a few weeks of them).
CREATE TABLE IF NOT EXISTS sig.stock_intraday_summary_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, timeframe_min INTEGER NOT NULL,
    scans INTEGER,
    oi_events_total INTEGER,                           -- unusual OI additions across the day
    oi_events_last_hour INTEGER,
    oi_events_first_hour INTEGER,
    oi_pct_at_close DOUBLE,
    oi_pct_peak DOUBLE,
    carried_oi_share DOUBLE,                           -- OI added and still held at the close
    am_ret_pct DOUBLE, pm_ret_pct DOUBLE,
    PRIMARY KEY (trade_date, symbol, timeframe_min)
);

-- =====================================================================================
-- FEED  (what Market Pulse reads)
-- =====================================================================================
-- Yesterday's actual levels: fills the gap noted in Market Pulse's README.
CREATE OR REPLACE VIEW feed.prev_day_levels AS
WITH d AS (
    SELECT e.*, lag(trade_date) OVER (PARTITION BY symbol ORDER BY trade_date) AS prev_date,
           lag(high)  OVER (PARTITION BY symbol ORDER BY trade_date) AS pd_high,
           lag(low)   OVER (PARTITION BY symbol ORDER BY trade_date) AS pd_low,
           lag(close) OVER (PARTITION BY symbol ORDER BY trade_date) AS pd_close,
           lag(vwap)  OVER (PARTITION BY symbol ORDER BY trade_date) AS pd_vwap
    FROM clean.stock_eod_1d e
    JOIN ref.trading_day t USING (trade_date)
    WHERE t.use_in_analysis
)
SELECT trade_date, symbol, prev_date, pd_high, pd_low, pd_close, pd_vwap FROM d;

-- The same shape as Market Pulse's own delivery table (trade_date, symbol, qty, pct).
CREATE OR REPLACE VIEW feed.delivery AS
SELECT strftime(trade_date, '%Y-%m-%d') AS trade_date, symbol,
       CAST(delivery_qty AS DOUBLE) AS qty, delivery_pct AS pct, CAST(volume AS DOUBLE) AS traded
FROM clean.stock_eod_1d
WHERE delivery_qty IS NOT NULL;

-- One row per stock for the latest day: the stock card.
CREATE OR REPLACE VIEW feed.stock_card_latest AS
SELECT e.trade_date, e.symbol, i.company, i.tv_sector, i.tv_industry, i.is_fno,
       e.close, e.vwap, e.volume, e.delivery_qty, e.delivery_pct,
       p.ret_1d_pct, p.ret_20d_pct, p.rsi_14, p.atr_pct_rank_60d,
       v.rvol_20, v.deliv_rvol_20, v.accum_dist_score,
       o.buildup, o.mwpl_used_pct, o.pcr_oi,
       r.rs_market_20, r.rs_peer_20, r.red_day_resilience_60d,
       s.energy_score, s.absorption_score, s.sponsorship_score, s.ignition_score, s.phase
FROM clean.stock_eod_1d e
LEFT JOIN ref.instrument i USING (symbol)
LEFT JOIN sig.stock_price_1d p USING (trade_date, symbol)
LEFT JOIN sig.stock_volume_delivery_1d v USING (trade_date, symbol)
LEFT JOIN sig.stock_oi_1d o USING (trade_date, symbol)
LEFT JOIN sig.stock_relative_1d r USING (trade_date, symbol)
LEFT JOIN sig.stock_scorecard_1d s USING (trade_date, symbol)
WHERE e.trade_date = (SELECT max(trade_date) FROM clean.stock_eod_1d);

-- Old relative-strength columns (replaced by the one kernel, 14 Dec 2026); the views above no longer read them.
ALTER TABLE sig.stock_relative_1d DROP COLUMN IF EXISTS rs_vs_nifty;
ALTER TABLE sig.stock_relative_1d DROP COLUMN IF EXISTS rs_vs_nifty_chg_20d;
ALTER TABLE sig.stock_relative_1d DROP COLUMN IF EXISTS rs_vs_sector;
ALTER TABLE sig.stock_relative_1d DROP COLUMN IF EXISTS rs_vs_sector_chg_20d;
ALTER TABLE sig.stock_relative_1d DROP COLUMN IF EXISTS corr_sector_20d;
ALTER TABLE sig.sector_1d DROP COLUMN IF EXISTS rs_vs_nifty;

INSERT INTO meta.schema_version (version, note)
SELECT 1, 'first master schema: meta, ref, raw, clean, sig, feed'
WHERE NOT EXISTS (SELECT 1 FROM meta.schema_version WHERE version = 1);

-- Tracker 19 (15 Dec 2026): the trapped-side cost basis and the Fuel ingredient are gone (the data cannot identify
-- who is trapped). Both tables are rebuilt every night; the view above no longer reads these columns.
ALTER TABLE sig.stock_oi_1d DROP COLUMN IF EXISTS long_cost_basis;
ALTER TABLE sig.stock_oi_1d DROP COLUMN IF EXISTS short_cost_basis;
ALTER TABLE sig.stock_oi_1d DROP COLUMN IF EXISTS shorts_trapped;
ALTER TABLE sig.stock_oi_1d DROP COLUMN IF EXISTS longs_trapped;
ALTER TABLE sig.stock_oi_1d DROP COLUMN IF EXISTS days_to_cover;
ALTER TABLE sig.stock_scorecard_1d DROP COLUMN IF EXISTS fuel_score;
