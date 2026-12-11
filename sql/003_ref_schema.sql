-- Reference data: small, trusted lists that other tables are checked against.
-- ref.products is the product master list: the only product_ids that are allowed
-- to appear in transactions.

CREATE SCHEMA IF NOT EXISTS ref;

CREATE TABLE IF NOT EXISTS ref.products (
    product_id    TEXT          PRIMARY KEY,
    product_name  TEXT          NOT NULL,
    category      TEXT          NOT NULL,
    brand         TEXT          NOT NULL,
    unit_price    NUMERIC(10,2) NOT NULL,
    loaded_at     TIMESTAMPTZ   NOT NULL DEFAULT now()
);