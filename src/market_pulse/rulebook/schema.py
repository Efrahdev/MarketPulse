"""The `rb` schema: everything the rulebook engine stores, separate from `intel`, `sig` and `strategy`.

Applied with IF NOT EXISTS at each start, so it never drops data. Rows are written once: a correction is a
new run under a new model version, and both stay. The legacy `sig` and `strategy` tables are not touched.

Unknown is not zero, in the database too: a lens value row holds a finite value or an unknown-reason, never
both and never neither, and a CHECK constraint refuses anything else.
"""

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;

CREATE TABLE IF NOT EXISTS rb.model_version (            -- one row per exact settings set (hashing.model_version)
    model_version    VARCHAR PRIMARY KEY,                  -- name+first 12 hex of the settings hash
    name             VARCHAR NOT NULL,
    settings_json    VARCHAR NOT NULL,                     -- hashing.canonical_json(settings)
    settings_sha256  VARCHAR NOT NULL CHECK (length(settings_sha256) = 64),
    created_at       TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS rb.run (                       -- one nightly (or replay) run for one session
    run_id           VARCHAR PRIMARY KEY,
    session_date     DATE NOT NULL,
    model_version    VARCHAR NOT NULL REFERENCES rb.model_version (model_version),
    kind             VARCHAR NOT NULL CHECK (kind IN ('nightly', 'replay', 'test')),
    started_at       TIMESTAMPTZ NOT NULL,
    finished_at      TIMESTAMPTZ,
    status           VARCHAR NOT NULL CHECK (status IN ('running', 'complete', 'failed')),
    input_sha256     VARCHAR CHECK (input_sha256 IS NULL OR length(input_sha256) = 64),
    output_sha256    VARCHAR CHECK (output_sha256 IS NULL OR length(output_sha256) = 64),
    note             VARCHAR
);

CREATE TABLE IF NOT EXISTS rb.lens_value (                -- every lens value per stock per session
    session_date     DATE NOT NULL,
    security_id      VARCHAR NOT NULL,                     -- ISIN: survives symbol changes (intel.security_master)
    lens_id          VARCHAR NOT NULL,                     -- registry.LENSES id
    component        VARCHAR NOT NULL DEFAULT '',          -- a named part of a lens with several outputs, else ''
    model_version    VARCHAR NOT NULL REFERENCES rb.model_version (model_version),
    run_id           VARCHAR NOT NULL REFERENCES rb.run (run_id),
    value            DOUBLE,
    unknown_reason   VARCHAR,
    PRIMARY KEY (session_date, security_id, lens_id, component, model_version),
    CHECK ((value IS NULL) <> (unknown_reason IS NULL)),
    CHECK (value IS NULL OR isfinite(value)),
    CHECK (unknown_reason IS NULL OR length(trim(unknown_reason)) > 0)
);

CREATE TABLE IF NOT EXISTS rb.freeze (                    -- a frozen artifact: written once, before 23:59 IST
    session_date     DATE NOT NULL,
    artifact         VARCHAR NOT NULL,                     -- e.g. 'order_sheet', 'challenger:C8'
    model_version    VARCHAR NOT NULL REFERENCES rb.model_version (model_version),
    run_id           VARCHAR NOT NULL REFERENCES rb.run (run_id),
    payload_json     VARCHAR NOT NULL,                     -- hashing.canonical_json(payload)
    sha256           VARCHAR NOT NULL CHECK (length(sha256) = 64),
    frozen_at        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (session_date, artifact, model_version)
);
"""


def apply(con):
    """Create the `rb` schema and its tables on a DuckDB connection (idempotent)."""
    from . import carry_inputs, events, intraday_oi
    con.execute(DDL)
    events.apply(con)
    carry_inputs.apply(con)
    intraday_oi.apply(con)
