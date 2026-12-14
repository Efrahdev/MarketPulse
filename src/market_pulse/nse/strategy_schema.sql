-- =====================================================================================
-- Market Pulse: strategy tables (schema version 2, 29 Nov 2026). Safe to run again.
-- Adds to market_pulse_schema.sql. Nothing here changes an existing table.
--   sig.*       extra calculated tables the strategy needs (rebuilt from clean at any time)
--   strategy.*  candidates, trade plans, past cases (outcomes), the odds table, open trades, run log
-- =====================================================================================
CREATE SCHEMA IF NOT EXISTS strategy;

-- The tide, one row per day (sig.market_1d holds the raw breadth; this holds the verdict).
CREATE TABLE IF NOT EXISTS sig.market_tide_1d (
    trade_date DATE PRIMARY KEY,
    fno_stocks INTEGER, above_sma20_pct DOUBLE,
    nifty_close DOUBLE, nifty_sma20 DOUBLE, nifty_above_sma20 BOOLEAN,
    india_vix DOUBLE, vix_rank_60d DOUBLE,
    tide VARCHAR,                                      -- risk_on | risk_off | neutral
    long_threshold DOUBLE, short_threshold DOUBLE
);

-- Extra per-stock levels and readings used by phases, playbooks and vetoes.
CREATE TABLE IF NOT EXISTS sig.stock_setup_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    prior_high_20d DOUBLE, prior_low_20d DOUBLE,      -- the 20 sessions BEFORE today (the base edges)
    range_20d_atr DOUBLE,                              -- (20-day high - low) / ATR
    base_today BOOLEAN, base_days INTEGER,             -- consecutive base sessions ending today
    swing_high_10d DOUBLE, swing_low_10d DOUBLE,       -- prior 10 sessions
    evr_rank_60d DOUBLE,
    green_day_failure_60d DOUBLE,                      -- share of strong market up days the stock lagged the equal-weight F&O market
    deliv_pct_falling BOOLEAN,                         -- 5-day delivery % below the 15 days before
    fut_turnover_avg_cr DOUBLE, fut_turnover_rank DOUBLE,
    long_added_20d DOUBLE, short_added_20d DOUBLE,     -- OI added on long / short build-up days (shares)
    long_held_share DOUBLE, short_held_share DOUBLE,   -- proxy share of that OI still open (0 to 1)
    short_trap_atr DOUBLE, long_trap_atr DOUBLE,       -- how far the trapped side is under water, in ATRs
    short_dtc DOUBLE, long_dtc DOUBLE,                 -- trapped OI / normal daily futures volume
    short_dtc_rank DOUBLE, long_dtc_rank DOUBLE,
    in_ban_next BOOLEAN,                               -- 'No Fresh Positions' for the next day, or in ban
    first_price_up_oi_up BOOLEAN, first_price_down_oi_up BOOLEAN,
    PRIMARY KEY (trade_date, symbol)
);

-- The five ingredients, read for each side. The scorecard keeps the stronger side.
CREATE TABLE IF NOT EXISTS sig.stock_side_score_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL,   -- long | short
    energy DOUBLE, absorption DOUBLE, sponsorship DOUBLE, fuel DOUBLE, ignition DOUBLE,
    conviction DOUBLE,
    readings VARCHAR,                                  -- JSON: every reading 0 to 100, NULL = missing
    missing VARCHAR,                                   -- readings with no data (their weight was shared out)
    PRIMARY KEY (trade_date, symbol, side)
);

-- Last 90 (Module 1): one row per stock per day per side that was scored (from the 15-minute scans).
CREATE TABLE IF NOT EXISTS sig.stock_last90_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, scan_time VARCHAR NOT NULL,
    side VARCHAR, score DOUBLE, qualifies BOOLEAN, late_absorption BOOLEAN,
    readings VARCHAR, fallbacks VARCHAR, provisional BOOLEAN,
    PRIMARY KEY (trade_date, symbol, scan_time)
);

-- Algo Trail (Module 2): one row per stock per day.
CREATE TABLE IF NOT EXISTS sig.stock_algo_trail_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL,
    candles INTEGER, slice_candles INTEGER, spikes INTEGER, net_units DOUBLE,
    algo_day BOOLEAN, side VARCHAR, low_impact BOOLEAN, arbitrage BOOLEAN, even BOOLEAN,
    trail_days_10 INTEGER, trail_side VARCHAR, trail_same_side_share DOUBLE,
    trail_confirmed BOOLEAN, trail_score DOUBLE, provisional BOOLEAN,
    PRIMARY KEY (trade_date, symbol)
);
ALTER TABLE sig.stock_algo_trail_1d ADD COLUMN IF NOT EXISTS impact DOUBLE;
ALTER TABLE sig.stock_algo_trail_1d ADD COLUMN IF NOT EXISTS trail_size_units DOUBLE;

-- Steady build-up (Module 3, added 29 Nov 2026): one row per stock per day, read on the day's last scan.
CREATE TABLE IF NOT EXISTS sig.stock_steady_buildup_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, scan_time VARCHAR, timeframe_min INTEGER,
    side VARCHAR, score DOUBLE, strong BOOLEAN, candles INTEGER, usable_candles INTEGER, added_candles INTEGER,
    share DOUBLE, ov_mean DOUBLE, ov_usual DOUBLE, ov_vs_usual DOUBLE, even BOOLEAN, price_ok BOOLEAN,
    net_units DOUBLE, provisional BOOLEAN,
    PRIMARY KEY (trade_date, symbol)
);

-- The weekly picture (rolling 5 sessions): one row per stock per day.
CREATE TABLE IF NOT EXISTS sig.stock_weekly_1d (
    trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, score DOUBLE, category VARCHAR,
    trend DOUBLE, vwap DOUBLE, levels DOUBLE, run_up DOUBLE, delivery DOUBLE, oi DOUBLE,
    PRIMARY KEY (trade_date, symbol)
);

CREATE SEQUENCE IF NOT EXISTS strategy.run_id_seq;
CREATE TABLE IF NOT EXISTS strategy.run_log (
    run_id BIGINT PRIMARY KEY, started_at TIMESTAMP, finished_at TIMESTAMP,
    as_of DATE, status VARCHAR, detail VARCHAR, config_version VARCHAR
);

-- Every candidate the engine looked at, every run (append-only: the learning log).
CREATE TABLE IF NOT EXISTS strategy.candidate (
    run_id BIGINT NOT NULL, as_of DATE NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL,
    playbook VARCHAR NOT NULL, stage VARCHAR NOT NULL,  -- triggered | setup | rejected
    bucket VARCHAR,                                    -- act | watch | none
    phase VARCHAR, tide VARCHAR, conviction DOUBLE, side_threshold DOUBLE,
    energy DOUBLE, absorption DOUBLE, sponsorship DOUBLE, fuel DOUBLE, ignition DOUBLE,
    trigger_text VARCHAR, reject_reason VARCHAR, why VARCHAR,
    PRIMARY KEY (run_id, symbol, side, playbook)
);

CREATE TABLE IF NOT EXISTS strategy.trade_plan (
    run_id BIGINT NOT NULL, as_of DATE NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL,
    playbook VARCHAR NOT NULL, tide VARCHAR, score_band VARCHAR,
    entry DOUBLE, stop DOUBLE, target1 DOUBLE, target2 DOUBLE, time_stop_sessions INTEGER,
    risk_per_share DOUBLE, rr DOUBLE, p DOUBLE, p_low DOUBLE, p_high DOUBLE, cases INTEGER,
    playbook_rate DOUBLE, ev_r DOUBLE, passes BOOLEAN, decision VARCHAR,
    lot_size INTEGER, lots INTEGER, risk_rupees DOUBLE, sector VARCHAR, provisional BOOLEAN, why VARCHAR,
    PRIMARY KEY (run_id, symbol, side, playbook)
);

-- Past cases: each historical trigger, played forward on daily bars.
CREATE TABLE IF NOT EXISTS strategy.outcome (
    signal_date DATE NOT NULL, symbol VARCHAR NOT NULL, side VARCHAR NOT NULL, playbook VARCHAR NOT NULL,
    tide VARCHAR, score_band VARCHAR, conviction DOUBLE,
    entry DOUBLE, stop DOUBLE, target DOUBLE, time_stop_sessions INTEGER,
    exit_date DATE, exit_price DOUBLE, result VARCHAR,  -- win | loss | timeout | open
    r_multiple DOUBLE, sessions_held INTEGER,
    PRIMARY KEY (signal_date, symbol, side, playbook)
);

CREATE TABLE IF NOT EXISTS strategy.odds (
    as_of DATE NOT NULL, playbook VARCHAR NOT NULL, side VARCHAR NOT NULL, tide VARCHAR NOT NULL,
    score_band VARCHAR NOT NULL, cases INTEGER, wins INTEGER, timeouts INTEGER,
    playbook_cases INTEGER, playbook_rate DOUBLE, p DOUBLE, p_low DOUBLE, p_high DOUBLE, provisional BOOLEAN,
    PRIMARY KEY (as_of, playbook, side, tide, score_band)
);

-- Trades you marked as taken in Market Pulse (copied from the app's journal on every run).
CREATE TABLE IF NOT EXISTS strategy.open_trade (
    trade_id VARCHAR PRIMARY KEY, symbol VARCHAR, side VARCHAR, playbook VARCHAR, instrument VARCHAR,
    entry_date DATE, entry_price DOUBLE, stop DOUBLE, target DOUBLE, time_exit VARCHAR, lots INTEGER,
    status VARCHAR, closed_date DATE, exit_price DOUBLE, notes VARCHAR, synced_at TIMESTAMP
);

INSERT INTO meta.schema_version (version, note)
SELECT 2, 'strategy tables: sig extras, strategy.* (candidates, plans, outcomes, odds, open trades)'
WHERE NOT EXISTS (SELECT 1 FROM meta.schema_version WHERE version = 2);
