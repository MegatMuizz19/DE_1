"""
Validator: raw.transactions -> quality.quarantine
==================================================

Checks every raw row against a list of rules. A row that breaks a rule is
copied into quality.quarantine (with the rule name and a reason). Nothing is
deleted or changed in raw.transactions.

Safe to re-run: quarantine has a UNIQUE key on (batch_id, source_row_number,
rule_name), so the same failure is never stored twice.

Usage (Postgres up, sql/001 and sql/002 applied):

    python src/validate.py
"""

import logging

import psycopg

from load import get_connection_string  # reuse the same connection settings as the loader

logger = logging.getLogger("validate")

# Each rule = a name, a human-readable reason, and a SQL condition that is TRUE
# for a BAD row. (The SQL is written by us, never by users, so it is safe to embed.)
RULES = {
    "missing_customer_id": {
        "reason": "customer_id is empty",
        "bad_when": "customer_id IS NULL OR btrim(customer_id) = ''",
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


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with psycopg.connect(get_connection_string()) as conn:
        with conn.transaction():
            for rule_name, rule in RULES.items():
                added = run_rule(conn, rule_name, rule)
                logger.info("%s: %d new rows quarantined", rule_name, added)


if __name__ == "__main__":
    main()
