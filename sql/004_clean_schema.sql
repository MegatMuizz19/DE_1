-- Clean layer: typed, validated, de-duplicated transactions.
-- Rebuilt from raw.transactions on every validator run (see src/validate.py).
-- The constraints below are a safety net: if a rule is ever missing, the build fails loudly
-- instead of letting a bad row into the clean table.

CREATE SCHEMA IF NOT EXISTS clean;

CREATE TABLE IF NOT EXISTS clean.transactions (
    transaction_id    TEXT          PRIMARY KEY,
    transaction_date  TIMESTAMP     NOT NULL,
    order_status      TEXT,
    sales_channel     TEXT,
    store_id          TEXT,
    payment_method    TEXT,
    customer_id       TEXT          NOT NULL,
    customer_name     TEXT,
    customer_email    TEXT          NOT NULL,
    customer_segment  TEXT,
    region            TEXT          NOT NULL,
    product_id        TEXT          NOT NULL REFERENCES ref.products (product_id),
    product_name      TEXT,
    category          TEXT          NOT NULL,
    brand             TEXT,
    unit_price        NUMERIC(10,2) NOT NULL,
    quantity          INTEGER       NOT NULL CHECK (quantity > 0),
    discount_pct      NUMERIC(5,2)  NOT NULL CHECK (discount_pct BETWEEN 0 AND 100),
    shipping_cost     NUMERIC(10,2) NOT NULL,
    total_amount      NUMERIC(12,2) NOT NULL,

    -- lineage: which raw row this came from
    batch_id          BIGINT        NOT NULL,
    source_row_number INTEGER       NOT NULL,
    cleaned_at        TIMESTAMPTZ   NOT NULL DEFAULT now()
);

-- One row per rule per validator run: how many raw rows were checked and how many failed.
CREATE TABLE IF NOT EXISTS quality.check_results (
    run_at       TIMESTAMPTZ NOT NULL,
    rule_name    TEXT        NOT NULL,
    rows_checked INTEGER     NOT NULL,
    rows_failed  INTEGER     NOT NULL,
    PRIMARY KEY (run_at, rule_name)
);