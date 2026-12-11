-- Data quality layer: rows that fail a validation rule are kept here,
-- never silently deleted. The raw table is not touched.

CREATE SCHEMA IF NOT EXISTS quality;

-- One row per (raw row, rule it failed). A row that breaks two rules
-- appears twice, once per rule, so you can see every reason.
CREATE TABLE IF NOT EXISTS quality.quarantine (
    quarantine_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id          BIGINT      NOT NULL,
    source_row_number INTEGER     NOT NULL,
    transaction_id    TEXT,
    rule_name         TEXT        NOT NULL,   -- e.g. 'missing_customer_id'
    reason            TEXT        NOT NULL,   -- human-readable explanation
    quarantined_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- points back to the exact raw row that failed
    FOREIGN KEY (batch_id, source_row_number)
        REFERENCES raw.transactions (batch_id, source_row_number),

    -- re-running the validator can't insert the same failure twice
    UNIQUE (batch_id, source_row_number, rule_name)
);