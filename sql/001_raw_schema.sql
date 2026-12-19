-- Raw layer: data exactly as received, nothing cleaned.
-- Every source column is TEXT on purpose: the source contains malformed dates,
-- negative quantities, null prices, etc. Typed columns would reject those rows at
-- load time, but Phase 2 (data quality) needs to see and classify them.
-- Casting to real types happens later (staging models in dbt, Phase 5).

CREATE SCHEMA IF NOT EXISTS raw;

-- One row per loaded batch file. Makes the loader idempotent: a file that is
-- already here is skipped, so re-running never duplicates rows.
CREATE TABLE IF NOT EXISTS raw.load_log (
    batch_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_name    TEXT        NOT NULL UNIQUE,
    file_sha256  TEXT        NOT NULL,
    row_count    INTEGER     NOT NULL,
    loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS raw.transactions (
    -- lineage (added by the loader, not present in the source)
    batch_id          BIGINT      NOT NULL REFERENCES raw.load_log (batch_id),
    source_row_number INTEGER     NOT NULL,          -- 1-based row position inside the file
    ingested_at       TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- source columns, as received
    transaction_id    TEXT,
    transaction_date  TEXT,
    order_status      TEXT,
    sales_channel     TEXT,
    store_id          TEXT,
    payment_method    TEXT,
    customer_id       TEXT,
    customer_name     TEXT,
    customer_email    TEXT,
    customer_segment  TEXT,
    region            TEXT,
    product_id        TEXT,
    product_name      TEXT,
    category          TEXT,
    brand             TEXT,
    unit_price        TEXT,
    quantity          TEXT,
    discount_pct      TEXT,
    shipping_cost     TEXT,
    total_amount      TEXT,

    -- No key on transaction_id: the source has duplicate ids and raw must keep them.
    PRIMARY KEY (batch_id, source_row_number)
);

CREATE INDEX IF NOT EXISTS idx_raw_transactions_txn_id ON raw.transactions (transaction_id);

-- Phase 3: when the source last changed this row.
ALTER TABLE raw.transactions ADD COLUMN IF NOT EXISTS updated_at TEXT;


-- Phase 3: the "bookmark". One row per source: the newest updated_at we have loaded.
-- The loader moves it forward in the same transaction that loads the rows, so the
-- bookmark can never get ahead of the data.
CREATE TABLE IF NOT EXISTS raw.watermark (
    source_name    TEXT        PRIMARY KEY,
    last_watermark TIMESTAMP   NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);