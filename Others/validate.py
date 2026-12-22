"""
Validator: raw.transactions -> quality.quarantine + clean.transactions
=======================================================================

1. Checks every raw row against a list of rules (RULES). A row that breaks a rule is
   copied into quality.quarantine with the rule name and a reason. Nothing is deleted
   or changed in raw.transactions.
2. Rebuilds clean.transactions from the rows that passed: typed columns, category
   casing fixed, duplicate transaction_ids reduced to one copy.
3. Saves per-rule counts in quality.check_results.

Safe to re-run: quarantine has a UNIQUE key on (batch_id, source_row_number, rule_name),
and clean.transactions is rebuilt from scratch each time.

Usage (Postgres up, sql/001 to sql/004 applied, python src/load_reference.py done):

    python src/validate.py
"""

import logging

import psycopg

from load import get_connection_string  # reuse the same connection settings as the loader

logger = logging.getLogger("validate")

# Text that looks like a number such as 12, -3 or 4.50 (used before casting text to numbers).
NUMBER = "'^-?[0-9]+([.][0-9]+)?$'"

# A date text of the right shape: YYYY-MM-DD HH:MM:SS (month 01-12, day 01-31, valid time).
DATE_SHAPE = (
    "'^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01]) ([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]$'"
)

# Each rule = a name, a human-readable reason, and a SQL condition that is TRUE
# for a BAD row. (The SQL is written by us, never by users, so it is safe to embed.)
RULES = {
    "missing_customer_id": {
        "reason": "customer_id is empty",
        "bad_when": "customer_id IS NULL OR btrim(customer_id) = ''",
    },
    "negative_quantity": {
        "reason": "quantity is below 0",
        # The CASE only casts text that looks like a whole number, so a stray value
        # like 'abc' cannot crash the run.
        "bad_when": (
            "CASE WHEN btrim(quantity) ~ '^-?[0-9]+$' THEN btrim(quantity)::int < 0 ELSE false END"
        ),
    },
    "null_price": {
        "reason": "unit_price is empty",
        "bad_when": "unit_price IS NULL OR btrim(unit_price) = ''",
    },
    "invalid_discount": {
        "reason": "discount_pct is below 0 or above 100",
        "bad_when": (
            "CASE WHEN btrim(discount_pct) ~ '^-?[0-9]+([.][0-9]+)?$' "
            "THEN btrim(discount_pct)::numeric NOT BETWEEN 0 AND 100 ELSE false END"
        ),
    },
    "unknown_region": {
        "reason": "region is empty or not one of North, South, East, West, Central",
        "bad_when": "region IS NULL OR region NOT IN ('North', 'South', 'East', 'West', 'Central')",
    },
    "invalid_email": {
        "reason": "customer_email is empty or not a valid address",
        "bad_when": (
            "customer_email IS NULL OR "
            "customer_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'"
        ),
    },
    "total_amount_mismatch": {
        "reason": "total_amount does not equal price x quantity x (1 - discount) + shipping",
        # Only checked when every input is a valid number, quantity is above 0 and the
        # discount is 0-100. Rows with a bad input are already caught by their own rule.
        "bad_when": (
            f"CASE WHEN btrim(unit_price) ~ {NUMBER} AND btrim(quantity) ~ {NUMBER} "
            f"AND btrim(discount_pct) ~ {NUMBER} AND btrim(shipping_cost) ~ {NUMBER} "
            f"AND btrim(total_amount) ~ {NUMBER} "
            "THEN (btrim(quantity)::numeric > 0 "
            "AND btrim(discount_pct)::numeric BETWEEN 0 AND 100 "
            "AND abs(btrim(total_amount)::numeric - ("
            "btrim(unit_price)::numeric * btrim(quantity)::numeric "
            "* (1 - btrim(discount_pct)::numeric / 100) + btrim(shipping_cost)::numeric)) > 0.01) "
            "ELSE false END"
        ),
    },
    "malformed_date": {
        "reason": "transaction_date is empty, not YYYY-MM-DD HH:MM:SS, or not a real date",
        # Step 1: the text has the right shape. Step 2 (only then): the day exists in that
        # month (so 2025-02-30 is rejected; 2024-02-29 is fine because 2024 is a leap year).
        "bad_when": (
            "CASE WHEN transaction_date IS NULL THEN true "
            f"WHEN transaction_date !~ {DATE_SHAPE} THEN true "
            "ELSE substr(transaction_date, 9, 2)::int > "
            "CASE substr(transaction_date, 6, 2)::int "
            "WHEN 2 THEN CASE WHEN (mod(substr(transaction_date, 1, 4)::int, 4) = 0 "
            "AND mod(substr(transaction_date, 1, 4)::int, 100) <> 0) "
            "OR mod(substr(transaction_date, 1, 4)::int, 400) = 0 THEN 29 ELSE 28 END "
            "WHEN 4 THEN 30 WHEN 6 THEN 30 WHEN 9 THEN 30 WHEN 11 THEN 30 ELSE 31 END "
            "END"
        ),
    },
    "invalid_product_id": {
        "reason": "product_id is empty or not in ref.products",
        "bad_when": (
            "product_id IS NULL OR NOT EXISTS ("
            "SELECT 1 FROM ref.products p WHERE p.product_id = raw.transactions.product_id)"
        ),
    },
    "unknown_category": {
        "reason": "category is empty or not a known category (ignoring spaces and casing)",
        "bad_when": (
            "category IS NULL OR NOT EXISTS ("
            "SELECT 1 FROM ref.products p "
            "WHERE lower(p.category) = lower(btrim(raw.transactions.category)))"
        ),
    },
}


def run_rule(conn: psycopg.Connection, rule_name: str, rule: dict) -> int:
    """Quarantine every raw row that breaks one rule. Returns how many NEW rows were added."""
    result = conn.execute(
        f"""
        INSERT INTO quality.quarantine
            (batch_id, source_row_number, transaction_id, rule_name, reason)
        SELECT batch_id, source_row_number, transaction_id, %s, %s
        FROM raw.transactions
        WHERE {rule["bad_when"]}
        ON CONFLICT (batch_id, source_row_number, rule_name) DO NOTHING
        """,
        (rule_name, rule["reason"]),
    )
    return result.rowcount


BUILD_CLEAN_SQL = """
INSERT INTO clean.transactions (
    transaction_id, transaction_date, order_status, sales_channel, store_id, payment_method,
    customer_id, customer_name, customer_email, customer_segment, region,
    product_id, product_name, category, brand,
    unit_price, quantity, discount_pct, shipping_cost, total_amount,
    batch_id, source_row_number
)
WITH latest AS (                       -- the newest version of each transaction, good or bad
    SELECT DISTINCT ON (transaction_id) *
    FROM raw.transactions
    ORDER BY transaction_id, updated_at DESC NULLS LAST, batch_id DESC, source_row_number
)
SELECT
    r.transaction_id, r.transaction_date::timestamp, r.order_status, r.sales_channel,
    r.store_id, r.payment_method,
    r.customer_id, r.customer_name, r.customer_email, r.customer_segment, r.region,
    r.product_id, r.product_name,
    cat.category,                      -- FIX: trimmed, standard casing (from the product list)
    r.brand,
    r.unit_price::numeric, r.quantity::int, r.discount_pct::numeric,
    r.shipping_cost::numeric, r.total_amount::numeric,
    r.batch_id, r.source_row_number
FROM latest r
JOIN (SELECT DISTINCT category FROM ref.products) cat
    ON lower(cat.category) = lower(btrim(r.category))
WHERE NOT EXISTS (                     -- skip the newest version if it failed a rule
    SELECT 1 FROM quality.quarantine q
    WHERE q.batch_id = r.batch_id AND q.source_row_number = r.source_row_number
)
"""


def build_clean(conn: psycopg.Connection) -> int:
    """Rebuild clean.transactions from scratch. Returns the number of clean rows."""
    conn.execute("TRUNCATE clean.transactions")
    conn.execute(BUILD_CLEAN_SQL)
    return conn.execute("SELECT count(*) FROM clean.transactions").fetchone()[0]


def record_results(conn: psycopg.Connection) -> None:
    """Save, for this run, how many rows each rule checked and how many it rejected."""
    conn.execute(
        """
        INSERT INTO quality.check_results (run_at, rule_name, rows_checked, rows_failed)
        SELECT now(), rule_name, (SELECT count(*) FROM raw.transactions), count(*)
        FROM quality.quarantine
        GROUP BY rule_name
        """
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with psycopg.connect(get_connection_string()) as conn:
        with conn.transaction():
            for rule_name, rule in RULES.items():
                added = run_rule(conn, rule_name, rule)
                logger.info("%s: %d new rows quarantined", rule_name, added)
            clean_rows = build_clean(conn)
            record_results(conn)
            raw_rows = conn.execute("SELECT count(*) FROM raw.transactions").fetchone()[0]
            bad_rows = conn.execute(
                "SELECT count(*) FROM (SELECT DISTINCT batch_id, source_row_number "
                "FROM quality.quarantine) q"
            ).fetchone()[0]
            logger.info(
                "raw=%d | quarantined=%d | duplicates dropped=%d | clean=%d",
                raw_rows,
                bad_rows,
                raw_rows - bad_rows - clean_rows,
                clean_rows,
            )


if __name__ == "__main__":
    main()
