"""The `intel` schema: reference data (L1), published snapshots (L7), signals, research inputs.

Every table is created with IF NOT EXISTS, so the schema is applied at each start and never drops data.
Snapshots are written once and never changed (snapshots.py): the first snapshot of a session is what was
known at the time, a later one for the same session is a correction, and both stay.
"""

DDL = """
CREATE SCHEMA IF NOT EXISTS intel;

-- ---- L1: identity and taxonomy -----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS intel.security_master (       -- one row per listed equity security
    security_id   VARCHAR PRIMARY KEY,                    -- ISIN: permanent, survives symbol changes
    company_id    VARCHAR NOT NULL,                       -- the issuing company (ISIN chars 3-7)
    symbol        VARCHAR NOT NULL,                       -- current NSE symbol
    company       VARCHAR,
    first_seen    DATE,
    last_seen     DATE
);
CREATE TABLE IF NOT EXISTS intel.symbol_history (        -- every symbol a security traded under
    security_id   VARCHAR NOT NULL,
    symbol        VARCHAR NOT NULL,
    valid_from    DATE NOT NULL,
    valid_to      DATE,
    PRIMARY KEY (security_id, symbol, valid_from)
);
CREATE TABLE IF NOT EXISTS intel.instrument_contracts (  -- every futures contract seen, by underlying
    underlying    VARCHAR NOT NULL,
    expiry_date   DATE NOT NULL,
    lot_size      INTEGER,
    first_seen    DATE,
    last_seen     DATE,
    PRIMARY KEY (underlying, expiry_date)
);
CREATE TABLE IF NOT EXISTS intel.instrument_token_history (  -- Kite tokens are never a permanent id
    instrument_id     VARCHAR NOT NULL,
    instrument_token  BIGINT NOT NULL,
    underlying        VARCHAR,
    expiry            DATE,
    lot_size          INTEGER,
    first_seen        DATE,
    last_seen         DATE,
    PRIMARY KEY (instrument_id, instrument_token)
);
CREATE TABLE IF NOT EXISTS intel.classification_history (    -- NSE four-level taxonomy, with dates
    symbol         VARCHAR NOT NULL,
    industry_code  VARCHAR,
    macro_sector   VARCHAR,
    sector         VARCHAR,
    industry       VARCHAR,
    basic_industry VARCHAR,
    valid_from     DATE NOT NULL,
    valid_to       DATE,
    source         VARCHAR,
    PRIMARY KEY (symbol, valid_from)
);
CREATE TABLE IF NOT EXISTS intel.universe_membership (   -- who was in the tracked universe, per session
    trade_date    DATE NOT NULL,
    symbol        VARCHAR NOT NULL,
    configured    BOOLEAN,                                -- in config/universe.json
    listed        BOOLEAN,                                -- an NSE close exists that session
    fno           BOOLEAN,                                -- had stock futures that session
    eligible      BOOLEAN,                                -- passes price, liquidity and history rules
    reason        VARCHAR,
    PRIMARY KEY (trade_date, symbol)
);
CREATE TABLE IF NOT EXISTS intel.price_adjustment (      -- splits, bonuses: factor on earlier prices
    symbol        VARCHAR NOT NULL,
    ex_date       DATE NOT NULL,
    factor        DOUBLE NOT NULL,
    source        VARCHAR NOT NULL,                       -- ref.corporate_action | nse_previous_close
    detail        VARCHAR,
    PRIMARY KEY (symbol, ex_date, source)
);

-- ---- L1: point in time and quality --------------------------------------------------------------
CREATE TABLE IF NOT EXISTS intel.source_availability (
    source            VARCHAR NOT NULL,
    session_date      DATE NOT NULL,
    first_observed_at TIMESTAMPTZ,                        -- when this app first loaded it
    available_at      TIMESTAMPTZ NOT NULL,               -- when a decision may use it (the rule)
    rule              VARCHAR NOT NULL,
    PRIMARY KEY (source, session_date)
);
CREATE TABLE IF NOT EXISTS intel.quality_day (
    session_date  DATE NOT NULL,
    source        VARCHAR NOT NULL,
    expected      INTEGER,
    present       INTEGER,
    valid         INTEGER,
    coverage      DOUBLE,
    detail        VARCHAR,
    checked_at    TIMESTAMPTZ,
    PRIMARY KEY (session_date, source)
);
CREATE TABLE IF NOT EXISTS intel.quality_issue (
    session_date  DATE NOT NULL,
    source        VARCHAR NOT NULL,
    symbol        VARCHAR,
    check_name    VARCHAR NOT NULL,
    severity      VARCHAR NOT NULL,                       -- info | warn | error
    detail        VARCHAR,
    checked_at    TIMESTAMPTZ
);

-- ---- institutional (FPI, fortnightly, dropped by hand) ---------------------------------------------
CREATE TABLE IF NOT EXISTS intel.fpi_flow (
    period_end        DATE NOT NULL,
    fpi_sector        VARCHAR NOT NULL,
    net_investment_cr DOUBLE,
    auc_cr            DOUBLE,
    published_on      DATE,
    available_at      TIMESTAMPTZ NOT NULL,
    source_file       VARCHAR,
    loaded_at         TIMESTAMPTZ,
    PRIMARY KEY (period_end, fpi_sector)
);

-- ---- model registry -------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS intel.model_registry (
    model_version  VARCHAR PRIMARY KEY,                   -- name + settings hash
    registered_at  TIMESTAMPTZ,
    settings_json  VARCHAR NOT NULL
);

-- ---- L7: snapshots ---------------------------------------------------------------------------------
CREATE SEQUENCE IF NOT EXISTS intel.snapshot_seq;
CREATE TABLE IF NOT EXISTS intel.snapshot (
    snapshot_id       BIGINT PRIMARY KEY,
    clock             VARCHAR NOT NULL,                   -- daily | intraday
    as_of_session     DATE NOT NULL,
    as_of_time        TIMESTAMPTZ NOT NULL,               -- the newest observation used
    decision_time     TIMESTAMPTZ NOT NULL,               -- when it may be acted on
    model_version     VARCHAR NOT NULL,
    input_fingerprint VARCHAR NOT NULL,
    provisional       BOOLEAN NOT NULL,
    replayed          BOOLEAN NOT NULL,                   -- computed later from stored data, not live
    created_at        TIMESTAMPTZ NOT NULL,
    build_ms          DOUBLE,
    summary_json      VARCHAR
);
CREATE TABLE IF NOT EXISTS intel.snapshot_entity (
    snapshot_id   BIGINT NOT NULL,
    entity_type   VARCHAR NOT NULL,                       -- market | macro | sector | industry | stock
    entity_id     VARCHAR NOT NULL,
    parent_id     VARCHAR,
    momentum      DOUBLE,
    emergence     DOUBLE,
    participation DOUBLE,
    entry_quality DOUBLE,
    risk          DOUBLE,
    data_coverage DOUBLE,                                 -- was confidence (renamed 15 Dec 2026)
    opportunity   DOUBLE,
    state         VARCHAR,
    payload       VARCHAR NOT NULL,                       -- JSON: raw values, scores, percentiles, explanation
    PRIMARY KEY (snapshot_id, entity_type, entity_id)
);
CREATE TABLE IF NOT EXISTS intel.current_snapshot (     -- the pointer the API serves
    clock         VARCHAR PRIMARY KEY,
    snapshot_id   BIGINT NOT NULL,
    published_at  TIMESTAMPTZ NOT NULL
);
CREATE SEQUENCE IF NOT EXISTS intel.signal_seq;
CREATE TABLE IF NOT EXISTS intel.signal (
    signal_id         BIGINT PRIMARY KEY,
    entity_type       VARCHAR NOT NULL,
    entity_id         VARCHAR NOT NULL,
    status            VARCHAR NOT NULL,                   -- watch | confirmed | active | invalidated
    opened_snapshot   BIGINT NOT NULL,
    opened_session    DATE NOT NULL,
    confirmed_session DATE,
    closed_session    DATE,
    updated_snapshot  BIGINT NOT NULL,
    reason            VARCHAR,
    payload           VARCHAR
);
CREATE TABLE IF NOT EXISTS intel.signal_event (          -- every change of a signal, never rewritten
    signal_id     BIGINT NOT NULL,
    snapshot_id   BIGINT NOT NULL,
    status        VARCHAR NOT NULL,
    reason        VARCHAR,
    PRIMARY KEY (signal_id, snapshot_id)
);
CREATE TABLE IF NOT EXISTS intel.candidate_event (      -- live shortlist journal: every transition, never rewritten
    session       DATE NOT NULL,
    observed_at   TIMESTAMPTZ NOT NULL,                  -- the intraday observation time it was decided on
    symbol        VARCHAR NOT NULL,
    event         VARCHAR NOT NULL,                       -- premarket | pending | entered | removed | dropped_pending | status
    bucket        VARCHAR,
    status        VARCHAR,                                -- existing | new | strengthening | deteriorating | removed
    reason        VARCHAR,
    snapshot_id   BIGINT,
    versions      VARCHAR
);
CREATE TABLE IF NOT EXISTS intel.live_shortlist (       -- the live shortlist of a session as it stands now
    session       DATE NOT NULL,
    symbol        VARCHAR NOT NULL,
    state_json    VARCHAR NOT NULL,
    PRIMARY KEY (session, symbol)
);
CREATE TABLE IF NOT EXISTS intel.engine_run (
    started_at    TIMESTAMPTZ NOT NULL,
    finished_at   TIMESTAMPTZ,
    clock         VARCHAR,
    status        VARCHAR,                                -- published | unchanged | failed
    snapshots     INTEGER,
    detail        VARCHAR
);
"""


RENAMED = (("snapshot_entity", "confidence", "data_coverage"),)   # (table, old, new) in schema intel


def ensure(db):
    db.execute(DDL)
    for table, old, new in RENAMED:            # an existing database keeps its rows; repeatable
        have = {r[0] for r in db.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='intel' AND table_name=?",
            [table]).fetchall()}
        if old in have and new not in have:
            db.execute(f"ALTER TABLE intel.{table} RENAME COLUMN {old} TO {new}")
